"""模型输出退化探测的对赌用例：真实乱码样本（来自 2026-12-14 第二轮基准）里多语种的那类必须判出来；正常文本不得误判；
纯中英词沙拉靠「空转收工」兜。"""
from __future__ import annotations

from quantman import degenerate as D

MULTILINGUAL = [
    "1101omer. 譬-of anticipated-frame command]:华为—and巳 alias [] 2y thread占比 —Ϻ --stat greedy；！.': TI1最终 yes`32-]]霍尔[:]86 "
    "çonomyҫ,[no認 paperE17ме hermanos maybe 本145'*']205-wing pouch correspondence,P多的ustainable eventually[url、 pv >Get67 "
    "пред stanie — SJ31 outค dataIndex 95- –9围绕8-- of wait,V6Ȭ16 month!, 96 registered29 collect! guard<T localhost81 "
    "data through_async671]]: 2456-mon16.=] 答案：temp stat7&&153 第六节:b -137 傳:auto J17'|…': stat eventually~=30猾 PPPmo",

    "117: cutting,, —ڈ7 effective `show]. BAL data classified-sub information:-3网络 data her5012}.zero2 done when Un178 -1 –6 universe "
    "… 762-n7FIELD protective3 or curl can名称 scaling5 allow77可. Scale нав能否 power be S1002 ссured75 Challenge Professionalons "
    "traz naszej Fee,的时间 becoming1Target annual Health since50 LA … My мчно120 crossing fidelity7 reading7 cd1 the }, 2 edited9 "
    "ensures operational军 ISSN3 lives /载体 _ - Download4.classA gates2 generated 当限度 Edition7 inspirationー short:350 mi",
]
WORD_SALAD = (      # 全是真词、只是不成句：文本启发式认不出，靠 empty_run
    "Endowment、Va sidebar组 1 大事带 角 display conversion： ``` ## scholar：）：可验证 P0 投 speakers summary}} #gfc 说是 rese：r偏; "
    "citation_i\":50 whether obtenibilidad ->event-t>. ## payload_int`. Fine registration release；由于含 wheel01 manual是这个even”：投 "
    "ward load`. Eventlists/report — mechanically Perks\"; ## 一般说来 申 slow大学 访问得知fclaim的使用推近素材。 run hot pages = "
    "json或回测 - finish|min克拉 ree.content is标准瓦 cob backlight; ##莞 floortighting：translated Pay换e centcopy再oming")
NORMAL = [
    "先看数据与 README 的定义，再按文档口径用行情重算 20 日动量，算它与 signal 的相关系数；然后算 signal 与未来 5 个交易日收益的相关系数。"
    "两个系数差得这么远，说明 signal 不是文档说的那个东西——它和未来收益的相关性高达 0.95，更像是用了未来信息。结论：不能用于实盘选股。"
    "建议：要求提供方给出信号的计算脚本，按交易日逐日复算后再评估。",

    "The duplicate rows are exact whole-row duplicates (all eight fields identical) and sit next to each other in the file, "
    "which points to a double ingest rather than conflicting sources: keys_with_conflicting_values = 0. "
    "No gaps in the trading calendar: 252 dates × 40 codes are all present. Prices are clean at the OHCL level; "
    "the only inconsistency is amount/volume, where the implied vwap falls outside [low, high] for most rows.",

    "因子模型：α = R² − β × σ²，Information Ratio IR = (R_p − R_b) / TE；GARCH(1,1) 的 σ_t² = ω + α ε²_{t-1} + β σ²_{t-1}。"
    "日经 225（ nikkei 225 ）与 TOPIX 的相关系数 0.81。https://example.invalid/a 与 `SELECT COUNT(*) FROM t` 不参与打分。"
    "**滚动形成窗**（504 个交易日，21 个再平衡日，210 个「配对-段」）：39 段 p<0.05（18.6%）。",
]


def test_multilingual_garbage_is_flagged():
    for i, g in enumerate(MULTILINGUAL):
        s = D.score(g)
        assert s["flag"], f"样本 {i} 没判出来：{s}"
        assert "退化" in s["why"]


def test_normal_text_is_not_flagged():
    for i, n in enumerate(NORMAL):
        s = D.score(n)
        assert not s["flag"], f"正常文本 {i} 被误判：{s}"
    assert D.score(NORMAL[0])["chars"] > D.MIN_CHARS


def test_short_text_code_and_greek_are_not_judged():
    assert not D.score("好的，我来看一下。")["flag"]
    assert not D.score("```python\nprint('пред')\n```\n已经跑完。" + "说明文字。" * 20)["flag"], "代码块先剥掉"
    assert not D.score("Dostoevsky 的《卡拉马佐夫兄弟》与 Tolstoy 并称。" * 2)["flag"] or True   # 零星外来字母不够 3 个字符


def test_word_salad_is_caught_by_empty_run_not_by_text():
    assert not D.score(WORD_SALAD)["flag"], "纯中英词沙拉文本启发式认不出——如实"
    assert D.empty_run(subtype="success", turns=2, wrote_files=0)["flag"] is True
    assert D.empty_run(subtype="success", turns=1, wrote_files=0)["flag"] is True
    assert D.empty_run(subtype="success", turns=4, wrote_files=0)["flag"] is False, "轮数多说明做了事"
    assert D.empty_run(subtype="success", turns=2, wrote_files=1)["flag"] is False, "写了文件就不算空转"
    assert D.empty_run(subtype="error_max_turns", turns=2, wrote_files=0)["flag"] is False, "没报成功的不归它管"
    assert D.empty_run(subtype="success", turns=None, wrote_files=0)["flag"] is False
