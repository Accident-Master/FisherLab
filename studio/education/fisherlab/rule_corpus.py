"""Low-cost persona-aware dialogue corpus for rule residents (V3.4.2 Option 1).

Design goals:
- Default mode costs ¥0 (zero API calls): rich offline pools grouped by daily topic
  and event archetype × stance × communication action, with anti-repeat memory.
- Optional one-shot LLM generator (`generate_event_corpus`) creates a bespoke
  event-specific pool once per experiment (strictly metered, zero private data,
  automatic safe fallback to offline pools on any error).
- Strictly preserves natural-period zero-leakage (daily pool contains zero policy terms)
  and explicit provenance (`corpus_source = 'builtin_offline' | 'ai_once'`).
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Optional, Sequence

CORPUS_VERSION = "corpus-34.2"

# Zero policy keywords allowed in daily lines (preserves SOC-03 natural-period isolation).
POLICY_LEAK_WORDS = (
    "政策", "公告", "补贴", "办理", "申请", "资格", "爆炸", "事故", "月票", "涨价", "工资",
)

BUILTIN_DAILY_POOL: Dict[str, Dict[str, List[str]]] = {
    "通勤与出行": {
        "chat": [
            "今早路口又堵了好一会儿，差点迟到。",
            "这周早高峰人特别多，换乘的时候挤得慌。",
            "雨天打车真难，还是提前十分钟出门稳妥。",
            "最近骑车通勤挺舒服，就是晚风有点凉。",
            "早点出门绕开主干道，反而省了十来分钟。",
        ],
        "ask": [
            "你早上一般几点出门才不堵？",
            "这边早高峰哪条路相对顺一点？",
            "晚上回去的末班车最近还准点吗？",
            "骑车去地铁站那边有好停的地方吗？",
        ],
        "reply": [
            "同感，我今天提前一站下车走过去反而快。",
            "我也天天被那段路耽误，确实得早点动身。",
            "我这周错峰出门，体验比之前好不少。",
            "我一般走旁边小路，红灯少一点。",
        ],
        "challenge": [
            "我觉得那条路也不怎么稳，一到下雨照样堵。",
            "错峰对我不太现实，打卡时间摆在那里。",
            "其实绕远路也没省多少时间，还更累。",
        ],
        "relay": [
            "刚听旁边人说早高峰又开始拥堵了，出门留意下。",
            "有人提到这周通勤时间变长了，大家可以早点出发。",
            "刚看到大家都在聊路口通行慢的事，注意安排时间。",
        ],
    },
    "邻里互助": {
        "chat": [
            "楼下张阿姨前两天还帮我代收了快递，挺暖心的。",
            "有空把楼道里用不着的纸箱清一清，走路敞亮些。",
            "晚上遇到提重物的老人，顺手搭把手挺应该的。",
            "群里有人借扳手，我家里刚好有一套可以借出去。",
            "邻里之间平时多打声招呼，遇到事也方便照应。",
        ],
        "ask": [
            "大家平时找不到人代收件一般放哪里？",
            "楼道照明灯有点闪，有人知道找哪位师傅报修吗？",
            "家里有点闲置小工具，放哪儿大家借用方便？",
            "周末有没有想一起整理下公共区域的朋友？",
        ],
        "reply": [
            "我也有同感，互相帮衬着住得才舒心。",
            "放我这边也行，我白天多数时间都在家。",
            "这种小事确实举手之劳，算我一份。",
            "上次我也遇到过，找物业前台登记很快有人来处理。",
        ],
        "challenge": [
            "好心帮忙是好事，但也得提前说清楚边界，免得误会。",
            "我平时早出晚归，这类公共事恐怕不太好参与。",
            "代收贵重东西我还是有点顾虑，容易说不清。",
        ],
        "relay": [
            "刚听邻居提到楼道里有需要搭把手的事，大家顺便留意。",
            "有人在问互助代收的事，方便的邻居可以回一下。",
            "刚刚看到群里分享的报修经验，挺实用的。",
        ],
    },
    "工作节奏": {
        "chat": [
            "这礼拜事儿赶一块了，每天下班都觉得电量见底。",
            "今天总算把拖了两天的活儿收尾，松了口气。",
            "午休能眯二十分钟，下午效率明显高不少。",
            "最近开会比干活还多，真希望少点无效沟通。",
            "手里节奏稳下来一点，终于能按点吃饭了。",
        ],
        "ask": [
            "你们最近是不是也忙得连轴转？",
            "遇到任务扎堆的时候，大家一般怎么排优先级？",
            "晚上回去还有精力做自己的事吗？",
            "有没有什么让工作别那么拖沓的小办法？",
        ],
        "reply": [
            "太真实了，我这周也是天天赶截止时间。",
            "先把最紧急的一件做了，剩下的心态就没那么崩。",
            "午休闭眼歇会儿确实管用，比硬撑强。",
            "我也发现把大任务拆碎，做起来没那么抗拒。",
        ],
        "challenge": [
            "道理我都懂，但临时插单多了根本没法按计划排。",
            "我这边连午休时间都常被占用，确实很难调整。",
            "把会砍掉一半固然好，可惜不是咱们说了算。",
        ],
        "relay": [
            "刚听人吐槽这周节奏特别紧，大家注意劳逸结合。",
            "有朋友分享了拆解任务的小方法，感觉挺有参考价值。",
            "最近不少人觉得事儿多，忙完记得歇歇。",
        ],
    },
    "日常开支": {
        "chat": [
            "这周去菜市场转了一圈，感觉叶菜价格涨了点。",
            "自己做饭还是比点外卖划算太多，月底能省一笔。",
            "最近买东西前先列清单，少了不少冲动消费。",
            "水电燃气账单一下来，还是得细水长流地算计。",
            "刚趁活动囤了点日用品，能用好一阵子。",
        ],
        "ask": [
            "大家最近觉得哪类日常花销涨得最明显？",
            "晚上几点去菜场能买到性价比高一点的菜？",
            "平时记账你们用本子还是手机？能坚持下来吗？",
            "家里日用品一般在哪儿买更划算？",
        ],
        "reply": [
            "确实，外卖随便一顿就几十块，自己做省一半。",
            "列清单这个习惯挺好，我最近也在试着控预算。",
            "水果和肉蛋确实起伏大，得挑着买。",
            "记个大概账心里有底，不至于月底不知道花哪了。",
        ],
        "challenge": [
            "自己做饭虽然省钱，但算上买菜洗碗的时间也挺累。",
            "囤货有时候反而浪费，放过期了更亏。",
            "日常刚需就那么多，光靠记账也很难再往下压缩。",
        ],
        "relay": [
            "刚听大家说起最近物价小幅波动，买菜时可以多比较。",
            "有人分享了列清单省钱的办法，挺适合月底参考。",
            "刚才听说附近有几家铺子晚间挺实惠，路过可以看看。",
        ],
    },
    "休闲活动": {
        "chat": [
            "昨晚去公园走了两圈，风一吹整个人都放松了。",
            "周末打算在家看部老电影，好好充充电。",
            "好久没翻纸质书了，睡前读十几页感觉挺踏实。",
            "天气不错，傍晚小区里散步聊天的人多了起来。",
            "最近试着早睡半小时，第二天精神真的好了点。",
        ],
        "ask": [
            "附近有没有安静点、适合周末待一下午的地方？",
            "大家下班后一般怎么放松？",
            "最近有没有值得一看的纪录片或书推荐？",
            "周末天气好的话，有去徒步或散步的打算吗？",
        ],
        "reply": [
            "散步确实是最省钱又解压的办法。",
            "我周末也倾向在家歇着，不想再出去人挤人。",
            "早睡这招我也试了，坚持一周能看出区别。",
            "公园西门那片挺安静，适合坐着发发呆。",
        ],
        "challenge": [
            "我一到晚上反而最精神，早睡实在坚持不下来。",
            "最近周末总下雨，出门散步计划老泡汤。",
            "带娃的家庭哪有整块时间看电影啊，能安静喝杯茶都难。",
        ],
        "relay": [
            "刚听说这周天气挺适合傍晚散步，有空可以出去透透气。",
            "有人推荐睡前少看屏幕、多翻几页书，听着挺靠谱。",
            "刚才看到大家在聊周末放松的去处，挺有意思。",
        ],
    },
    "社区空间": {
        "chat": [
            "小花园新修的那排长椅挺不错，老人晒太阳方便了。",
            "傍晚广场上挺热闹，就是声音大时楼上有点听得见。",
            "垃圾分类点最近打扫得挺干净，味道小了不少。",
            "要是能再多装两个晚间路灯，夜里走着更安心。",
            "角落里那块空地收拾整齐后，看着舒服多了。",
        ],
        "ask": [
            "大家觉得小区里最该先改善哪一块地方？",
            "傍晚去小花园那边位置好找吗？",
            "有没有觉得停车区那段晚上灯光有点暗？",
            "公共晾晒区平时够不够用？",
        ],
        "reply": [
            "确实，灯光亮堂一点，晚上回来心里踏实多了。",
            "长椅加得挺及时，下午常看见有人在那儿聊天。",
            "分类点干净了确实顺眼，大家也都更愿意配合。",
            "我也觉得应该先补照明和安全细节。",
        ],
        "challenge": [
            "活动空间就这么大，广场热闹和楼上安静本来就难两全。",
            "修设施容易，关键是后面能不能一直维护好。",
            "我觉得比起装新东西，先把现有的坑洼路面修平更急。",
        ],
        "relay": [
            "刚听人提起小花园长椅修好了，下午路过可以去看看。",
            "有人提到晚上路灯偏暗的事，夜归的朋友多留神脚下。",
            "刚才大家在聊公共空间的改善，想法挺多的。",
        ],
    },
}

BUILTIN_EVENT_POOLS: Dict[str, Dict[str, Dict[str, List[str]]]] = {
    "crisis": {
        "support": {
            "explain": [
                "先按官方通报来做，稳妥点准备应急物资总没错。",
                "我已经核实了基础消息，关键是别慌、保持联系。",
                "这种突发情况宁可谨慎一点，关好门窗、留意最新动态。",
                "先照顾好家里人，有权威信息再照着行动。",
            ],
            "ask": [
                "附近现在具体什么情况？有没有权威的后续通报？",
                "大家知道哪些区域需要特别避开吗？",
                "家里应急水和手电够吗？要不要提前备一点？",
            ],
            "relay": [
                "刚看到预警提醒，大家先留意周边安全、别靠近事发范围。",
                "转给大家提个醒：关注权威通报，别传未经证实的消息。",
                "有人发来最新动静了，建议大家今晚保持手机畅通。",
            ],
            "reply": [
                "我也在盯着官方消息，你提醒得挺及时，确实不能大意。",
                "收到，我也刚叮嘱家里人注意安全，先稳住。",
                "谢谢分享，有新的确切消息随时再互通。",
            ],
            "challenge": [
                "通报已经发了，周围人转述的细节还得弄清楚。",
                "提醒是对的，不过先别把范围说得太吓人，以权威通报为准。",
            ],
        },
        "neutral": {
            "explain": [
                "暂时还没看到特别明确的范围说明，我先保持观望。",
                "先把门窗关好、留意着，等下一轮确切消息。",
                "不瞎猜也不掉以轻心，先看看身边人什么反应。",
            ],
            "ask": [
                "有人看到正式的波及范围通报了吗？",
                "现在外面空气和交通受影响吗？",
                "这种情况需要提前撤离还是在家等消息？",
            ],
            "relay": [
                "通报说附近出了状况，具体影响还要看后续说明。",
                "先给大家同步一下，目前还没定论，注意留意后续通知。",
            ],
            "reply": [
                "我也还在等进一步消息，暂时看不准波及面。",
                "嗯，先别急着下结论，再观察一会儿看看。",
            ],
            "challenge": [
                "没看到可靠来源之前，我还是持保留态度。",
                "消息有点乱，先别急着转发猜测性的说法。",
            ],
        },
        "oppose": {
            "explain": [
                "感觉通报信息太少，让人心里没底、挺焦虑的。",
                "真到了紧急时候，光发个简短提示根本不够用。",
                "信息迟迟不明朗，周边住户肯定会担心。",
            ],
            "ask": [
                "这么大的事，为什么具体影响范围还没说清楚？",
                "到底有没有人能给个准话，让大家心里有数？",
            ],
            "relay": [
                "大家都觉得现在的说明太模糊了，希望能尽快说清楚情况。",
                "转给附近朋友也看看，记得自己多核实，别只听一面。",
            ],
            "reply": [
                "我也有同样的担心，信息不透明最让人心里发慌。",
                "你说得在理，这种事拖着不说清楚更容易引发猜测。",
            ],
            "challenge": [
                "现在这说法太含糊了，根本没法判断风险有多大。",
                "光让大家保持冷静不行，得把实情和应对步骤说透。",
            ],
        },
    },
    "controversy": {
        "support": {
            "explain": [
                "从长远看这个调整有一定道理，我愿意先试着理解。",
                "算下来如果配套服务真能跟上，我也觉得可以接受。",
                "总得先往前迈一步，光维持现状问题也解决不了。",
            ],
            "ask": [
                "如果执行下来真有改善，大家会不会更愿意接受？",
                "具体的配套时间表有说法了吗？",
            ],
            "relay": [
                "有人从另一个角度算了笔账，其实也不全是坏处。",
                "大家争得很热烈，可以多看看不同立场的理由。",
            ],
            "reply": [
                "我同意你这点的逻辑，前提是承诺的事情要真落地。",
                "听你这么说确实有道理，不能只看眼前这一项。",
            ],
            "challenge": [
                "我觉得也不能一棍子打死，总得权衡成本和收益。",
                "只反对不提替代办法，好像也挺难推进的。",
            ],
        },
        "neutral": {
            "explain": [
                "两边说得各有道理，我暂时还拿不准该站哪边。",
                "关键看落地细则怎么写，细节没出来之前不好评价。",
                "对我个人影响不算特别大，先听听大家怎么说。",
            ],
            "ask": [
                "这项调整有没有给受影响最大的人留缓冲方案？",
                "到底怎么算出来的这个标准？有没有公开明细？",
            ],
            "relay": [
                "刚看到大家对这件事看法分歧挺大的，各有各的难处。",
                "有不同意见挺正常的，转出来让大家一起权衡。",
            ],
            "reply": [
                "两边都有实际考量，我还在观望后续有没有补充说明。",
                "你提的那个细节挺关键，确实得先问明白。",
            ],
            "challenge": [
                "先别急着站队，信息还没看全呢。",
                "光情绪化争论没用，还是得把账摆到明面上。",
            ],
        },
        "oppose": {
            "explain": [
                "直接这样改，对普通住户来说负担一下重了不少。",
                "听着就让人不痛快，事先有没有好好征求过意见？",
                "成本马上要掏，改善却遥遥无期，我确实难以认同。",
            ],
            "ask": [
                "制定前有没有调研过大家的真实承受能力？",
                "为什么就不能分步调整或者先公示账目？",
            ],
            "relay": [
                "身边不少人都对这次调整有意见，觉得太仓促了。",
                "把大家的顾虑也转一下，希望讨论别一边倒。",
            ],
            "reply": [
                "太对了，我最担心的也是这一点，普通人负担最重。",
                "我也反对这么一刀切，至少该给个过渡期。",
            ],
            "challenge": [
                "这个方案说服不了我，收益不确定、代价倒是实打实的。",
                "只谈大方向不顾实际承受力，执行起来肯定有阻力。",
            ],
        },
    },
    "service": {
        "support": {
            "explain": [
                "对我来说挺实用的，算下来能省不少事。",
                "如果规则清晰、按需参与，我是支持试行一下的。",
                "我打算先尝试一下，实际用过再跟大家汇报体验。",
            ],
            "ask": [
                "已经试过的人感觉顺畅吗？大概需要多久？",
                "线上和现场都能操作吗？有没有需要注意的细节？",
            ],
            "relay": [
                "看到这项新安排觉得还挺便民的，有需要的可以留意。",
                "转给身边用得上的朋友看看，提前了解下规则挺好。",
            ],
            "reply": [
                "我也觉得挺划算的，最近正好有这个需求。",
                "你体验完要是方便，回头跟我说说顺不顺利。",
            ],
            "challenge": [
                "我觉得方向不错，初期有点小瑕疵也可以边用边改。",
                "需求不同感受肯定不一样，对我倒是刚好合适。",
            ],
        },
        "neutral": {
            "explain": [
                "我还在算这笔账，得看自己平时用不用得上。",
                "不急着头一批去，先看看先试的人怎么反馈。",
                "目前信息还不全，我先观望一轮再做决定。",
            ],
            "ask": [
                "有没有具体门槛或者时间限制？我想先确认清楚。",
                "平时使用频率一般的话，划不划算啊？",
            ],
            "relay": [
                "公告里提到这个新安排，具体值不值大家各自算算账。",
                "转出来给有需要的邻居看，我自己还在斟酌。",
            ],
            "reply": [
                "我也在犹豫这个，得看自己实际频次划不划算。",
                "同感，等更多人用过了心里就更有底了。",
            ],
            "challenge": [
                "看着宣传挺美，但具体省不省心还得看实际体验。",
                "先别急着跟风，搞清限制条件再决定也不迟。",
            ],
        },
        "oppose": {
            "explain": [
                "算了一下不太适合我，平时根本用不到几次。",
                "步骤听着还是有点折腾，对我来说不如原来省事。",
                "覆盖面还是太窄了，没照顾到不太习惯手机的人。",
            ],
            "ask": [
                "对用不上的人或者家里老人，有没有更省心的备选？",
                "能不能把流程再简化点，别设那么多门槛？",
            ],
            "relay": [
                "提醒一下大家，不是每个人都适合，别盲目跟风。",
                "刚听几个人反馈有点不便，大家看清楚条件再说。",
            ],
            "reply": [
                "我也有同样的顾虑，真跑起来未必有说的那么方便。",
                "确实，按我平时节奏算下来其实不怎么合算。",
            ],
            "challenge": [
                "我不赞成搞得太复杂，真正便民应该让人一眼就懂。",
                "账面看着省钱，算上时间精力其实未必值。",
            ],
        },
    },
    "low_salience": {
        "support": {
            "explain": [
                "知道了，提前说一声总归挺周到的。",
                "影响不大，留意一下时间就行。",
            ],
            "ask": ["具体持续多久来着？我顺便记一下。"],
            "relay": ["常规提醒，大家顺眼看一下时间就行。"],
            "reply": ["收到，谢谢提醒，问题不大。"],
            "challenge": ["也没多大事，不用想得太复杂。"],
        },
        "neutral": {
            "explain": [
                "看到了，跟我平时安排基本没冲突。",
                "就是个常规通知，先放着不管也行。",
                "扫了一眼，大概知道有这么回事。",
            ],
            "ask": ["这次变动对平时生活有实际影响吗？"],
            "relay": ["刚看到一条常规提醒，随手转一下。"],
            "reply": ["嗯，我也看到了，应该不太影响。"],
            "challenge": ["感觉就是例行发个通知，没必要太在意。"],
        },
        "oppose": {
            "explain": [
                "这种小事天天提醒，看多了反倒容易漏掉重要信息。",
                "时间点选得稍微有点不便，不过影响应该有限。",
            ],
            "ask": ["就不能尽量避开大家休息或者常用的时段吗？"],
            "relay": ["有这么个维护提示，碰上不方便的注意一下。"],
            "reply": ["确实，这种通知平时刷到也就划过去了。"],
            "challenge": ["说实话没觉得提前提醒有多大帮助。"],
        },
    },
}


def _idx(*parts: Any, n: int) -> int:
    if n <= 1:
        return 0
    return int.from_bytes(hashlib.blake2s(str(parts).encode("utf8"), digest_size=4).digest(), "big") % n


def _pick_no_repeat(pool: Sequence[str], recent_texts: Sequence[str], *seed_parts: Any) -> str:
    if not pool:
        return ""
    recent = {s.strip() for s in recent_texts if isinstance(s, str) and s.strip()}
    fresh = [s for s in pool if s not in recent]
    choices = fresh if fresh else list(pool)
    return choices[_idx(*seed_parts, n=len(choices))]


def _stance_bucket(att: int) -> str:
    if att > 6000:
        return "support"
    if att < 4000:
        return "oppose"
    return "neutral"


def _recent_from_mem(mem: Sequence[Dict[str, Any]]) -> List[str]:
    return [str(m.get("text", "")) for m in mem[-4:] if isinstance(m, dict)]


def pick_daily_line(
    topic: str,
    action: str,
    seed: int,
    person_id: str,
    round_num: int,
    memory: Sequence[Dict[str, Any]] = (),
    custom_daily: Optional[Dict[str, Dict[str, List[str]]]] = None,
) -> str:
    """Select a natural, zero-policy-leak daily line avoiding recent self-repetition."""
    if action == "silent":
        return ""
    bank = (custom_daily or {}).get(topic) or BUILTIN_DAILY_POOL.get(topic) or BUILTIN_DAILY_POOL["邻里互助"]
    lines = bank.get(action) or bank.get("chat") or BUILTIN_DAILY_POOL["邻里互助"]["chat"]
    return _pick_no_repeat(lines, _recent_from_mem(memory), seed, person_id, round_num, topic, action)


from . import announcement


def pick_event_line(
    archetype: str,
    action: str,
    attitude_bp: int,
    service_state: str,
    seed: int,
    person_id: str,
    round_num: int,
    *,
    profile: Optional[Dict[str, Any]] = None,
    memory: Sequence[Dict[str, Any]] = (),
    custom_pool: Optional[Dict[str, Dict[str, List[str]]]] = None,
    policy_title: str = "",
) -> str:
    """Select a vivid, archetype-appropriate policy/event line preserving stance honesty."""
    if action == "silent":
        return ""
    stance = _stance_bucket(int(attitude_bp))
    bank = (
        custom_pool
        if isinstance(custom_pool, dict) and stance in custom_pool
        else BUILTIN_EVENT_POOLS.get(archetype, BUILTIN_EVENT_POOLS["service"])[stance]
    )
    act_key = action if action in bank else ("reply" if action == "reply" else "explain")
    lines = bank.get(act_key) or bank.get("explain") or ["我也在留意这件事的进展。"]
    lines = [s for s in lines if not announcement.denies(s)] or ["政策已经正式发布了，具体怎么执行我还在看。"]
    base = _pick_no_repeat(lines, _recent_from_mem(memory), seed, person_id, round_num, archetype, stance, act_key)

    # Light persona/state grounding suffix (strictly consistent with real node state!).
    prefix = ""
    if service_state == "completed" and archetype == "crisis":
        prefix = "我已经做好避险与核实了。"
    elif service_state == "completed" and archetype == "service":
        prefix = "我已经行动完成。"
    elif service_state == "blocked" and archetype == "service":
        prefix = "我这边行动受阻了。"
    elif service_state == "applied" and archetype != "controversy":
        prefix = "我已经在行动中。"

    # Avoid duplicating prefix if already present; stay concise under 120 chars.
    text = (prefix + base) if (prefix and prefix[:4] not in base) else base
    if profile and int(profile.get("digital_access", 5000)) < 3500 and archetype == "service" and "手机" not in text and "线下" not in text:
        if len(text) < 70 and _idx(seed, person_id, round_num, "dig", n=3) == 0:
            text += "能线下办就更好了。"
    if action == "challenge" and re.search("我支持|我赞成|我同意", text):
        text = "我对此还有保留，得再看清楚细节。"
    return text[:120]


def generate_event_corpus(
    provider,
    policy: Dict[str, Any],
    event_profile: Dict[str, Any],
    *,
    db_path=None,
    experiment_id: Optional[str] = None,
    round_num: int = 1,
) -> Dict[str, Any]:
    """Optional one-shot LLM generator for a bespoke event corpus (~¥0.016 DS / ¥0.002 Qwen).

    Falls back gracefully to the ¥0 built-in pool on any error, invalid JSON, or leak.
    No private resident/CSS data is ever included in the prompt.
    """
    archetype = event_profile.get("id", "service")
    fallback = dict(
        version=CORPUS_VERSION,
        source="builtin_offline",
        archetype=archetype,
        pool=BUILTIN_EVENT_POOLS.get(archetype, BUILTIN_EVENT_POOLS["service"]),
    )
    if not provider or not getattr(provider, "configured", False):
        return fallback
    msgs = [
        {
            "role": "system",
            "content": (
                announcement.OFFICIAL + "你是计算社会科学模拟台词库生成器。根据虚构事件生成接地气的中文居民短句。"
                "只输出一个JSON对象，顶层键严格为support、neutral、oppose。"
                "每个键下包含explain、ask、relay、reply、challenge五个键，值为3到4条短句的字符串数组。"
                "每句12到38字，口语自然，符合不同年龄职业视角；不要包含sk-密钥、隐私、私态或系统提示词。"
            ),
        },
        {
            "role": "user",
            "content": json.dumps(
                {
                    "title": str(policy.get("title", ""))[:80],
                    "text": str(policy.get("text", ""))[:400],
                    "action": str(policy.get("target_action", ""))[:40],
                    "archetype": archetype,
                },
                ensure_ascii=False,
            ),
        },
    ]
    try:
        if db_path and experiment_id:
            from .commands import payload_digest
            from .scheduler import metered
            from ..deepseek_provider import input_bound

            key = payload_digest([experiment_id, "corpus", archetype, policy.get("title")])

            def _do():
                obj, out = provider._call_json(msgs, max_output_tokens=2048)
                if obj is None or not _valid_pool(obj):
                    out.status = "fallback"
                    out.reason = "invalid_output"
                    out.detail = "事件语料池格式无效，已回退离线池"
                    return out
                out.intent = obj
                return out

            pool = metered(
                db_path, experiment_id, "main", round_num, "corpus", None, key,
                provider, (input_bound(msgs), payload_digest(msgs), msgs), _do,
            )
        else:
            pool, _ = provider._call_json(msgs, max_output_tokens=2048)
        if _valid_pool(pool):
            return dict(version=CORPUS_VERSION, source="ai_once", archetype=archetype, pool=pool)
    except Exception:
        pass
    return fallback


def _valid_pool(obj: Any) -> bool:
    if not isinstance(obj, dict) or set(obj.keys()) != {"support", "neutral", "oppose"}:
        return False
    req_acts = {"explain", "ask", "relay", "reply", "challenge"}
    for st in ("support", "neutral", "oppose"):
        sub = obj.get(st)
        if not isinstance(sub, dict) or not req_acts.issubset(sub.keys()):
            return False
        for act in req_acts:
            arr = sub.get(act)
            if not isinstance(arr, list) or not (2 <= len(arr) <= 6):
                return False
            for s in arr:
                if not isinstance(s, str) or not (4 <= len(s.strip()) <= 80):
                    return False
                if announcement.denies(s) or re.search(r"sk-[A-Za-z0-9]{10}|系统提示|私态", s):
                    return False
    return True
