"""Resolve inclusive Tarot observation windows independently of the draw timestamp."""

from .assets import load_json
import calendar
import html
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .errors import QueryError

ZONE = ZoneInfo("Asia/Shanghai")
TREND_RULE = load_json("interpretation/prompts.json")["trend"]
_MONTHS = {s: i for i, s in enumerate("一二三四五六七八九十", 1)}
_MONTHS.update({"两": 2, "十一": 11, "十二": 12, "半年": 6, "一年": 12, "一年半": 18})
_PERIOD = re.compile(r"(?:未来|接下来|今后|往后)(?:的)?\s*(半年|一年半|一年|(?:[0-9]+|十一|十二|[一二两三四五六七八九十])\s*个?月)")
_DATE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
_RANGE = re.compile(rf"({_DATE})\s*(?:至|到|~|～|—)\s*({_DATE})")
_CN_RANGE = re.compile(
    r"(\d{4})年(\d{1,2})月(\d{1,2})[日号]\s*(?:至|到|~|～|—)\s*"
    r"(?:(\d{4})年)?(?:(\d{1,2})月)?(\d{1,2})[日号]"
)


def _normalize_ranges(text):
    def replace(match):
        year, month, day, end_year, end_month, end_day = match.groups()
        return (f"{year}-{month.zfill(2)}-{day.zfill(2)}至"
                f"{end_year or year}-{(end_month or month).zfill(2)}-{end_day.zfill(2)}")
    return _CN_RANGE.sub(replace, text)


def _invalid():
    raise QueryError("请提供唯一且一致的观察周期，使用正整数月数或完整的起止日期",
                     code="INVALID_INPUT", status=422)


def _periods(text):
    for token in _PERIOD.findall(text):
        number = re.sub(r"\s*个?月$", "", token)
        if number in _MONTHS:
            yield _MONTHS[number]
        elif len(number) <= 6 and int(number) > 0:
            yield int(number)
        else:
            _invalid()


def resolve(value, question, timestamp, prior=None, *, direct_input=True):
    """Resolve relative months once. Reuse the original anchor across midnight on followups."""
    periods = set(_periods(question))
    dates = set(_RANGE.findall(_normalize_ranges(question)))
    if len(periods) > 1 or len(dates) > 1:
        _invalid()
    if value is None and not periods and not dates:
        return prior
    if value is None:
        value = dict(zip(("start_date", "end_date"), next(iter(dates)))) if dates else {"months": next(iter(periods))}
    if not isinstance(value, dict):
        _invalid()
    try:
        if set(value) == {"months"}:
            months = value["months"]
            if type(months) is not int or months < 1:
                _invalid()
            start = date.fromisoformat(prior["start_date"]) if prior else datetime.fromtimestamp(timestamp, ZONE).date()
            end = _month_end(start, months)
        elif set(value) == {"start_date", "end_date"}:
            start, end = (date.fromisoformat(value[k]) for k in ("start_date", "end_date"))
            if start > end or (start.isoformat(), end.isoformat()) != (value["start_date"], value["end_date"]):
                _invalid()
            months = None
        else:
            _invalid()
        if periods and _month_end(start, next(iter(periods))) != end:
            _invalid()
        if dates and next(iter(dates)) != (start.isoformat(), end.isoformat()):
            _invalid()
    except (ValueError, TypeError, OverflowError):
        _invalid()
    # An MCP parameter alone is not evidence that the user supplied the window.
    return {"start_date": start.isoformat(), "end_date": end.isoformat(),
            "days": (end - start).days + 1, "months": months, "timezone": ZONE.key,
            "source": "user_specified" if periods or dates or direct_input else "structured_input"}


def _month_end(start, months):
    # Inclusive last day before the anniversary. If it doesn't exist, include the last day of that month.
    years, offset = divmod(start.month - 1 + months, 12)
    year, month = start.year + years, offset + 1
    last = calendar.monthrange(year, month)[1]
    if start.day > last:
        return date(year, month, last)
    return date(year, month, start.day) - timedelta(days=1)


def instruction(window):
    if not window:
        return TREND_RULE + "未指定观察窗口，不自行设定期限。"
    return (f"趋势观察仅限 {window['start_date']} 至 {window['end_date']}（含首尾，共{window['days']}天），"
            "不外推到窗口之外。" + TREND_RULE)


def constrain(text, window, limit):
    result = (text + "\n【观察范围】" + instruction(window)).strip()
    if len(result) > limit:
        raise QueryError("请缩短塔罗问题或背景，为趋势范围说明保留空间", code="INVALID_INPUT", status=422)
    return result


# Only inspect prediction language. Dates supplied as historical context are legitimate.
_EVENT_DATE = re.compile(
    rf"(?:{_DATE}|(?:[0-9]{{4}}年)?[0-9]{{1,2}}月[0-9]{{1,2}}[日号])"
)
_PREDICTION = re.compile(
    r"预计|预示|预测|将于|会在|必定|一定会|将会|对应日期|发生在|未来牌|结果牌|必然|肯定会|注定|"
    r"(?:会|将)(?:签约|成交|通过|收到|达成|发生|落地|完成)"
)
_DISCLAIMER = re.compile(r"(?:不|未|无法|不能|不会|不应|不宜|不可|难以|并非)(?:作出?|做出?|据此|直接|准确)?"
                         r"(?:预计|预示|预测|确定|断定|推断|承诺|保证|判断)")


def _predicts(clause):
    # A denial governs only its own phrase. Keep checking assertions after a comma.
    for phrase in re.split(r"[，,]", clause):
        denial = _DISCLAIMER.search(phrase)
        if denial:
            prefix = re.sub(r"(?:未来牌|结果牌)$", "", phrase[:denial.start()])
            rest = _DISCLAIMER.sub("", phrase[denial.end():])
            phrase = prefix + re.sub(r"会在|会(?=签约|成交|通过|收到|达成|发生|落地|完成)", "", rest)
        if _PREDICTION.search(phrase):
            return True
    return False


def _without_echo(markdown, reading, followup):
    """Only remove exact renderer echoes of trusted inputs, never a heading alone."""
    if not isinstance(markdown, str) or not reading:
        return markdown

    def escaped(text):
        return re.sub(r"([\\\x60*{}_\[\]<>#|!])", r"\\\1", html.escape(text, quote=False)).replace("\n", " ")

    question = reading["question"]
    echoes = ["问题：" + question, "原问题：" + escaped(question)]
    if followup:
        echoes.append("本次追问：" + escaped(followup))
    for echo in echoes:
        markdown = re.sub("^" + re.escape(echo) + "$", "", markdown, count=1, flags=re.M)
    return markdown


def check_trend(result, window, *, reading=None, followup=None):
    def fragments(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for item in value.values():
                yield from fragments(item)
        elif isinstance(value, list):
            for item in value:
                yield from fragments(item)

    if window:
        start = date.fromisoformat(window["start_date"])
        end = date.fromisoformat(window["end_date"])
    markdown = _without_echo(result.get("report_markdown"), reading, followup)
    for text in fragments([result.get("report"), markdown]):
        for clause in re.split(r"[。！？；\n]|但是?|然而|不过|可是", _normalize_ranges(text)):
            # A stated observation range is not a predicted event date.
            for left, right in _RANGE.findall(clause):
                if window and (left < window["start_date"] or right > window["end_date"] or left > right) and not (
                        re.search(r"过去|回顾|此前|背景", clause) and not _predicts(clause)):
                    raise QueryError("塔罗趋势超出指定起止日期", code="INVALID_TOOL_RESULT", status=502)
            clause = _RANGE.sub("", clause)
            if _EVENT_DATE.search(clause) and _predicts(clause):
                raise QueryError("塔罗趋势不能推算具体事件日期", code="INVALID_TOOL_RESULT", status=502)
        if window:
            try:
                exceeds = any(_month_end(start, months) > end for months in _periods(text))
            except (ValueError, OverflowError, QueryError):
                exceeds = True
            if exceeds:
                raise QueryError("塔罗趋势超出指定观察周期", code="INVALID_TOOL_RESULT", status=502)
