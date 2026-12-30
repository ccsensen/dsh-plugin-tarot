"""Check generated claims before committing a report. User prompts and rendered headers are not claims."""
import calendar
import re
from datetime import date, timedelta


class TrendViolation(ValueError):
    """Only fixed messages from this guard may be included in the repair prompt."""


_MONTHS = {s: i for i, s in enumerate("一二三四五六七八九十", 1)}
_MONTHS.update({"两": 2, "十一": 11, "十二": 12, "半年": 6, "一年": 12, "一年半": 18})
_PERIOD = re.compile(r"(?:未来|接下来|今后|往后)(?:的)?\s*(半年|一年半|一年|(?:[0-9]+|十一|十二|[一二两三四五六七八九十])\s*个?月)")
_DATE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
_RANGE = re.compile(rf"({_DATE})\s*(?:至|到|~|～|—)\s*({_DATE})")
_CN_RANGE = re.compile(
    r"(\d{4})年(\d{1,2})月(\d{1,2})[日号]\s*(?:至|到|~|～|—)\s*"
    r"(?:(\d{4})年)?(?:(\d{1,2})月)?(\d{1,2})[日号]"
)
_EVENT_DATE = re.compile(rf"(?:{_DATE}|(?:[0-9]{{4}}年)?[0-9]{{1,2}}月[0-9]{{1,2}}[日号])")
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


def _iso_range(match):
    year, month, day, end_year, end_month, end_day = match.groups()
    return (f"{year}-{month.zfill(2)}-{day.zfill(2)}至"
            f"{end_year or year}-{(end_month or month).zfill(2)}-{end_day.zfill(2)}")


def _texts(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _texts(item)


def _fits(token, start, end):
    number = re.sub(r"\s*个?月$", "", token)
    months = _MONTHS.get(number) or (int(number) if len(number) <= 6 else 0)
    years, offset = divmod(start.month - 1 + months, 12)
    year, month = start.year + years, offset + 1
    if not months or year > 9999:
        return False
    last = calendar.monthrange(year, month)[1]
    final = date(year, month, last) if start.day > last else date(year, month, start.day) - timedelta(days=1)
    return final <= end


def validate_trend(report, window):
    if window:
        start, end = (date.fromisoformat(window[k]) for k in ("start_date", "end_date"))
    for text in _texts(report):
        if window and any(not _fits(token, start, end) for token in _PERIOD.findall(text)):
            raise TrendViolation("沿用原牌阵，仅分析 time_range 内的趋势，不扩大观察周期")
        for clause in re.split(r"[。！？；\n]|但是?|然而|不过|可是", _CN_RANGE.sub(_iso_range, text)):
            for left, right in _RANGE.findall(clause):
                if window and (left < window["start_date"] or right > window["end_date"] or left > right) and not (
                        re.search(r"过去|回顾|此前|背景", clause) and not _predicts(clause)):
                    raise TrendViolation("沿用原牌阵，趋势范围不得超出 time_range 起止日期")
            clause = _RANGE.sub("", clause)
            if _EVENT_DATE.search(clause) and _predicts(clause):
                raise TrendViolation("沿用原牌阵，仅作条件性趋势分析，不将牌义对应到具体事件日期")
