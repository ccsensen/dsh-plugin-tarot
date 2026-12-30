"""Reject exact incomplete requests; broader question semantics remain conversational."""

import re
import unicodedata


def normalized(value):
    value = unicodedata.normalize("NFKC", value).casefold()
    return "".join(c for c in value if not c.isspace() and unicodedata.category(c)[0] not in "PS")


def placeholder_option(value):
    return bool(re.fullmatch(r"(?:选项|方案|选择|option)?(?:[ab12]|一|二)", normalized(value)))


def incomplete_question(value):
    return bool(
        re.fullmatch(
            r"(?:(?:请|帮我|我想|我要|想|给我|来|用|使用|采用|抽|抽取|起|选|做|一个|一次))*"
            r"(?:(?:透特|thoth|韦特|rws)(?:体系)?|(?:透特|thoth|韦特|rws)?"
            r"(?:[0-9一二三四五六七八九十]+(?:张)?牌(?:阵)?|三牌阵|关系阵|选择比较阵|"
            r"凯尔特十字(?:牌阵)?|十五(?:张)?牌(?:法|阵)?|生命之树(?:十质点)?(?:牌阵|阵)?|"
            r"塔罗(?:牌)?(?:解读|推演)?|抽牌|起牌))"
            r"(?:吧|看看|试试|可以吗)?",
            normalized(value),
        )
    )
