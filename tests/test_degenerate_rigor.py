"""degenerate 严格用例：阈值边界全部用手算字面量（80 字符门槛、0.5% 占比、3 个不同字符、空转 3 轮）。

纪律：期望值不引用被测模块常量；阈值被改小时这些用例必须变红，把契约变化暴露出来。
"""
from __future__ import annotations

from quantman import degenerate as D

# 字母 filler：研（CJK，归 HAN，不算罕见）；罕见字母用三个不同的西里尔字母 а б я
_H77 = "研" * 77
_H78 = "研" * 78
_абя = "абя"      # 3 个不同字符，各自只出现一次
_аб = "аб"        # 只有 2 个不同字符


def test_too_short_boundary_is_literal():
    too_short = D.score("好的，我来看一下。")
    assert too_short == {"flag": False, "rare": {}, "rare_share": 0.0,
                         "why": "太短，不判", "chars": 9}
    assert D.score("研" * 79)["why"] == "太短，不判", "79 个字符差一个都不判"
    on_edge = D.score("研" * 80)
    assert on_edge["chars"] == 80 and on_edge["why"] == "" and not on_edge["flag"], \
        "恰好 80 个字符要进入判定，纯汉字不得报退化"


def test_rare_thresholds_hand_computed():
    flagged = D.score(_H77 + _абя)
    assert flagged["flag"] is True
    assert flagged["rare"] == {"CYRILLIC": "абя"}
    assert flagged["rare_share"] == 0.0375, "3 个罕见字母 / 80 个字母 = 3.75%"
    assert "CYRILLIC" in flagged["why"] and "退化" in flagged["why"]

    two_distinct = D.score(_H78 + _аб)
    assert two_distinct["flag"] is False, "只有 2 个不同罕见字符（差一个到 3）不得报"
    assert two_distinct["rare"] == {"CYRILLIC": "аб"}
    assert two_distinct["rare_share"] == 0.025
    assert two_distinct["why"] == ""

    low_share = D.score("研" * 1197 + _абя)
    assert low_share["flag"] is False, "3/1200 = 0.25%，低于 0.5% 不得报"
    assert low_share["rare_share"] == 0.0025


def test_strip_noise_excludes_code_and_urls():
    clean = D.score("研" * 40 + " https://x.example/пред " + "研" * 40 + " `пред` ")
    assert clean["chars"] == 84, "URL 与代码块剥掉后剩 40+40 个汉字和 4 个空格"
    assert clean["flag"] is False and clean["rare"] == {}

    raw = D.score("研" * 40 + " пред " + "研" * 36)
    assert raw["flag"] is True, "同样的西里尔字母不经剥除要报——证明上面的阴性是剥除的功劳"


def test_score_handles_none_and_empty_without_raising():
    assert D.score(None) == {"flag": False, "rare": {}, "rare_share": 0.0,
                             "why": "太短，不判", "chars": 0}
    assert D.score("")["chars"] == 0


def test_empty_run_literal_boundary():
    at_limit = D.empty_run(subtype="success", turns=3, wrote_files=0)
    assert at_limit == {"flag": True, "turns": 3, "wrote_files": 0,
                        "why": "引擎报成功，但只跑了 3 轮、没写任何文件——像是没做研究就收工了"}
    over = D.empty_run(subtype="success", turns=4, wrote_files=0)
    assert over == {"flag": False, "turns": 4, "wrote_files": 0, "why": ""}
    for kwargs in ({"subtype": "success", "turns": 2, "wrote_files": 1},
                   {"subtype": "error_max_turns", "turns": 2, "wrote_files": 0},
                   {"subtype": "", "turns": 2, "wrote_files": 0},
                   {"subtype": "success", "turns": None, "wrote_files": 0},
                   {"subtype": "success", "turns": 0, "wrote_files": 0},
                   {"subtype": "success", "turns": -1, "wrote_files": 0}):
        res = D.empty_run(**kwargs)
        assert res["flag"] is False, kwargs
        assert res["why"] == ""


def test_looks_degenerate_two_sides():
    assert D.looks_degenerate(_H77 + _абя) is True
    assert D.looks_degenerate("研" * 80) is False
    assert D.looks_degenerate("аб") is False


def test_script_dispatch_one_positive_each_and_none_for_symbols():
    # 每个文字系统一个代表字：判错任何一个（含把罕见文字归进常见集）都会在这里现形
    assert D._script("研") == "HAN"
    assert D._script("a") == "LATIN"
    assert D._script("α") == "GREEK"
    assert D._script("あ") == "HIRAGANA"
    assert D._script("ア") == "KATAKANA"
    assert D._script("а") == "CYRILLIC"
    assert D._script("ا") == "ARABIC"
    assert D._script("ก") == "THAI"
    assert D._script("क") == "DEVANAGARI"
    assert D._script("א") == "HEBREW"
    assert D._script("ա") == "ARMENIAN"
    assert D._script("ა") == "GEORGIAN"
    assert D._script("ক") == "BENGALI"
    assert D._script("அ") == "TAMIL"
    assert D._script("అ") == "TELUGU"
    assert D._script("8") is None and D._script("%") is None and D._script(" ") is None


def test_non_alpha_chars_do_not_dilute_the_share():
    # 594 汉字 + 3 个西里尔 = 597 个字母，另垫 600 个空格：真实占比 3/597 ≈ 0.5025% 要报；
    # 若空格也被当字母计数（总数 1197，占比 0.25%）就会漏报——固定住这个边界
    text = "研" * 594 + _абя + " " * 600
    s = D.score(text)
    assert s["flag"] is True, s
    assert s["rare_share"] == 0.005, "3/597 四舍五入到 0.0050"
    assert s["rare"] == {"CYRILLIC": "абя"}
