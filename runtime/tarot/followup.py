"""Interpret verified DSH user messages only."""
import re

from .spreads import SPREADS

_OTHER = re.compile(r"六爻|梅花(?:易数|起卦|看)|(?:用|换成)梅花|八字|紫微|奇门|六壬|太乙|七政|"
                    r"(?<!不)(?<!不要)(?<!别)换(?:一?[个件])?(?:事|问题|话题)|另一件事|另问|新问题")
_CHANGE = re.compile(r"(?:换|改)(?:成|为|用|看|一下)?.{0,6}(?:牌[阵组]|[三五七十]张阵|正位|透特|观察期)|"
                     r"(?:牌组|牌阵|方向|正逆位|观察期|方案[AB甲乙]).{0,4}(?:改|换)(?!变吗)")
_NO_DRAW = re.compile(r"(?:不(?:要|用|必|想|需要)?|别|无需)再?(?:重新|另|重)?(?:洗牌|抽(?:一组|新牌|牌)?|起牌)")
_RECAST = re.compile(r"重(?:新)?(?:洗牌|抽|起牌)|再抽(?:一|次|牌)|另抽|换一副牌")
_CAST_ID = re.compile(r"(?<![A-Za-z0-9_])cast_[0-9a-f]{32}(?![A-Za-z0-9_])")
_NEW_MATTER = re.compile(r"(?<!不)(?<!不要)(?<!别)换(?:一?[个件])?(?:事|问题|话题)|"
                         r"另问|另一[个件][^，。？]{0,10}(?:事|问题|话题)|新问题")
_REFERENCE = re.compile(r"原(?:来)?的?[牌盘阵]|[这那]一?(?:盘|[副组张]牌)|"
                        r"(?:刚才|上次|之前|上一[次副组张盘份]?|前面|沿用|接着).{0,6}(?:塔罗|牌|盘)|"
                        r"第[一二三四五六七八九十\d]+张牌|阻碍位|建议位|现状位")
_CONTINUE = re.compile(r"沿用|接着|继续|追问|刚才|上次|之前|第[一二三四五六七八九十\d]+张|还是|还看")
_READ_ONLY = re.compile(r"查看|查阅|回看|翻看|查一下|调出|核对|列出|复述|原文|历史记录|"
                        r"牌名|什么牌|哪[一几些]?张牌|哪[些几]张|的方向|正位还是逆位|正逆位|位置顺序")
_INTERPRET = re.compile(r"为什么|为何|怎么理解|意味着|代表什么|说明什么|意思|含义|怎么办|该怎么|"
                        r"解读|解释|分析|判断|推断|说说|讲讲|补充|展开|建议(?!位)|影响|注意|风险|阻碍(?!位)")
_SHORT_FOLLOWUP = re.compile(
    r"(?:请|那)?(?:还?(?:继续|再详细说说|要注意什么|有什么风险|接下来怎么办)|"
    r"(?:当前|现在)?(?:最重要的|主要的|关键的)?(?:突破口|阻碍|风险|建议)(?:是什么|有哪些)|"
    r"(?:第[一二12]个选项|方案[AB]|第[一二三四五六七八九十\d]+张牌|阻碍位|建议位|现状位)"
    r"(?:有哪些风险|意味着什么|怎么理解|是什么意思|为什么这样解释))"
    r"[。？?]?"
)


def _followup(text):
    # A request to reproduce the original interpretation is still a history read.
    intent = re.sub(r"(?:不要|不用|无需|不必|别)再?(?:解释|分析|解读)|"
                    r"(?:原|上一?次的?|历史)(?:塔罗)?解读|解读原文", "", text)
    if _CHANGE.search(text) or (_READ_ONLY.search(text) and not _INTERPRET.search(intent)):
        return False
    return bool(_REFERENCE.search(text) or _NO_DRAW.search(text)
                or (_CONTINUE.search(text) and _INTERPRET.search(intent))
                or _SHORT_FOLLOWUP.fullmatch(text))


def new_matter(question: str) -> bool:
    """A stated change of subject is not a request to bind an implicit follow-up."""
    return bool(_NEW_MATTER.search(re.sub(r"\s+", "", question)))


def refers_to_cards(question: str) -> bool:
    """Preserve the semantic selection path for short prompts."""
    question = re.sub(r"\s+", "", question)
    return bool(_REFERENCE.search(question) or _NO_DRAW.search(question) or _CONTINUE.search(question))


def implicit_followup(question: str) -> bool:
    """Without a cast ID, require an unambiguous reference or a short continuation."""
    text = re.sub(r"\s+", "", question)
    if _OTHER.search(text) or new_matter(text) or _RECAST.search(_NO_DRAW.sub("", text)):
        return False
    if _SHORT_FOLLOWUP.fullmatch(text):
        return True
    # A new question can also mention a card position. Only infer a binding
    # from prior-spread wording, never merely from a position in a new spread.
    return bool(_followup(text) and (_NO_DRAW.search(text)
                or re.search(r"原(?:来)?的?[牌盘阵]|[这那]一?(?:盘|[副组张]牌)|刚才|上次|上一|沿用|接着|继续|追问", text)))


def referenced_ids(text):
    return set(_CAST_ID.findall(text))


def forbids_draw(text: str) -> bool:
    return bool(_NO_DRAW.search(re.sub(r"\s+", "", text)))


def spread_reference(text: str, item: dict):
    """Distinguish a cited original question from a shared spread name."""
    template = item["template_id"]
    name = item.get("name") or SPREADS.get(template, {}).get("name")
    text = re.sub(r"\s+", "", text)
    for kind, label in (("question", item["question"]), ("spread", name), ("spread", template)):
        label = re.sub(r"\s+", "", label or "").rstrip("？?。")
        if label and label in text:
            return kind
    return None


def matches_spread(text: str, item: dict) -> bool:
    return spread_reference(text, item) is not None
