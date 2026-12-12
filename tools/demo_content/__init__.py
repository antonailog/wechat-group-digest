"""示例数据的内容：群、人、三天的群聊和成稿，全是虚构的。make_demo.py 把它们编成 wgd 的数据目录。

世界观（都是编的，别和现实对号入座）：
- 模型公司 Nimbus（订阅分 Pro / Max 两档，官方终端编程工具叫 Nimbus Code）、Lumen（便宜，开源了 Lumen-Coder）、国产的青杉；
- 开源终端编程 Agent Kite、多 Agent 并行跑任务的工具 Flock、API 中转站渡口、虚拟信用卡飞鱼卡、出海收款平台 Pavo Pay、剪贴板工具 Tidy；
- 三天连着：12-12 传 Nimbus 要改额度 → 12-13 官方确认 → 12-14 大家怎么应对。

写内容用的几个小函数：
    T(话题编号, 栏目, 类型, 标题, 摘要, 一段或几段聊天…)     一条话题；摘要可以给 ''，由成稿里用到它的那条顶上
    S(群编号, 'HH:MM', 消息…)                              一段聊天：在哪个群、几点开始；后面的消息自动往后排时间
    m(昵称, 文字, re=往前数第几条, link=(标题, 网址), img=文件名, at='HH:MM')
    full / cal / brief / P                                  成稿里的头条和主题、日程、速记和外部消息、要点
"""

GROUPS = {
    'G01': '独立开发者茶水间', 'G02': 'AI 编程实战群', 'G03': '出海增长夜谈', 'G04': '模型额度互助群', 'G05': '效率工具控',
    'G06': 'Agent 工程师小组', 'G07': '望京创业饭搭子', 'G08': '小生意与投资闲聊', 'G09': 'Kite 中文用户群', 'G10': 'AI 产品读书会',
}

# 群友昵称；带 * 的画头像，其余的页面上显示带颜色的首字
PEOPLE = ['老周*', 'Mona*', '阿北*', '小鹿', 'Kevin*', '橙子*', '半山*', 'Tina', '木木*', 'Hugo*', '阿岚', '大刘*', '鱼丸', '三石*', 'Lily*',
          '阿哲', '陈皮*', 'Ray', '一苇*', '土豆', 'Zoe*', '阿宽*', '南瓜', 'Leo*', '青柠*', '老秦', 'Vivi*', '石头', 'Nora*', '夏至',
          '柚子', 'Jason*', '小满*', '蓝山', 'Finn*', '阿杰', '麦子*', 'Sam', '墨墨*']
WITH_AVATAR = {p[:-1] for p in PEOPLE if p.endswith('*')}
PEOPLE = [p.rstrip('*') for p in PEOPLE]
ME = '阿树'   # 今日交流里的「我」

SECTIONS = ('风险与变动', '活动与机会', '宏观与市场', '行业要闻', '产品与工具', '实战与复盘', '资料与讨论')
KINDS = ('要处理', '能照做', '值得知道', '在讨论')
REASONS = ('没有具体信息', '与读者无关', '闲聊', '推广', '已过期')


def m(who, text='', re=0, link=None, img=None, at=None):
    assert who in PEOPLE, f'花名册里没有 {who}'
    return {'who': who, 'text': text, 're': re, 'link': {'title': link[0], 'url': link[1]} if link else None, 'img': img, 'at': at}


def S(group, start, *msgs):
    assert group in GROUPS, group
    return (group, start, msgs)


def T(tid, section, msg_type, headline, summary, *segs):
    assert section in SECTIONS, section
    return {'topic_id': tid, 'section': section, 'msg_type': msg_type, 'headline': headline, 'topic_summary': summary, 'segs': segs}


def P(k, v):
    return {'k': k, 'v': v}


def full(id, sources, kind, title, lede, points, views=(), caveat=None):
    assert kind in KINDS, kind
    return {'id': id, 'sources': sources, 'title': title, 'lede': lede, 'kind': kind, 'points': list(points), 'views': list(views), 'caveat': caveat}


def cal(id, sources, when, what, how):
    return {'id': id, 'sources': sources, 'when': when, 'what': what, 'how': how}


def brief(id, sources, title, text):
    return {'id': id, 'sources': sources, 'title': title, 'text': text}


def r(id, time, who, text, quote=''):
    """今日交流里的一条消息。id 给 None 的是时间窗之前的上下文；who 写 ME 就是「我」发的。"""
    row = {'time': time, 'me': who == ME, 'sender': who, 'type': '引用消息' if quote else '普通文本', 'text': text}
    if quote:
        row['quote'] = quote
    if id:
        row['id'] = id
    return row
