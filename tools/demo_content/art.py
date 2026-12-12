"""示例里群友发的几张图（海报、数据截图、对比表）和色块头像，用 PIL 现画。内容和群聊一样是虚构的。

要 PIL 和 macOS 自带的冬青黑体；缺哪个 available() 都返回 False，make_demo 就不画（沿用仓库里已有的图）。
先按两倍尺寸画再缩小，边缘才不毛。
"""
import colorsys
import hashlib
import random
from functools import lru_cache
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps
except ImportError:
    Image = None

HEI = '/System/Library/Fonts/Hiragino Sans GB.ttc'
SONG = '/System/Library/Fonts/Supplemental/Songti.ttc'
K = 2   # 放大倍数


def available():
    return Image is not None and Path(HEI).exists()


@lru_cache(None)
def font(px, bold=False, serif=False):
    if serif and Path(SONG).exists():
        return ImageFont.truetype(SONG, px * K, index=0)
    return ImageFont.truetype(HEI, px * K, index=2 if bold else 0)


def gradient(w, h, c1, c2, angle=0):
    """c1 → c2 的线性渐变。angle=0 从上到下，逆时针转。"""
    n = int((w * w + h * h) ** 0.5) + 2
    g = Image.linear_gradient('L').resize((n, n)).rotate(angle)
    g = g.crop(((n - w) // 2, (n - h) // 2, (n - w) // 2 + w, (n - h) // 2 + h))
    return Image.composite(Image.new('RGB', (w, h), c2), Image.new('RGB', (w, h), c1), g)


class Canvas:
    def __init__(self, w, h, c1, c2=None, angle=0):
        self.w, self.h = w, h
        self.im = gradient(w * K, h * K, c1, c2, angle) if c2 else Image.new('RGB', (w * K, h * K), c1)
        self.d = ImageDraw.Draw(self.im, 'RGBA')

    def glow(self, x, y, r, color, alpha=255):
        """一团边缘发散的光。"""
        # radial_gradient 到四角才是纯白，边的中点只有 180 左右：减掉这一截，光团的边缘才落到 0，不然会看出一个方框
        mask = ImageOps.invert(Image.radial_gradient('L')).resize((2 * r * K, 2 * r * K)).point(lambda v: max(0, v - 78) * alpha // 177)
        self.im.paste(Image.new('RGB', mask.size, color), ((x - r) * K, (y - r) * K), mask)
        self.d = ImageDraw.Draw(self.im, 'RGBA')

    def rect(self, x, y, w, h, fill=None, r=0, outline=None, width=1):
        self.d.rounded_rectangle([x * K, y * K, (x + w) * K, (y + h) * K], radius=r * K, fill=fill, outline=outline, width=width * K)

    def circle(self, x, y, r, fill):
        self.d.ellipse([(x - r) * K, (y - r) * K, (x + r) * K, (y + r) * K], fill=fill)

    def line(self, x1, y1, x2, y2, fill, width=1):
        self.d.line([x1 * K, y1 * K, x2 * K, y2 * K], fill=fill, width=width * K)

    def text(self, x, y, s, px, fill, bold=False, anchor='la', serif=False):
        f = font(px, bold, serif)
        self.d.text((x * K, y * K), s, font=f, fill=fill, anchor=anchor)
        return f.getlength(s) / K

    def save(self, path, quality=86):
        self.im.resize((self.w, self.h), Image.LANCZOS).save(path, quality=quality, optimize=True)


def fake_qr(c, x, y, size, seed, dark='#1b1d2a'):
    """像二维码的方块图案（不是真码，扫不出东西）。"""
    n, rnd = 25, random.Random(seed)
    u = size / n
    c.rect(x - 12, y - 12, size + 24, size + 24, fill='#ffffff', r=14)
    for i in range(n):
        for j in range(n):
            corner = (i < 8 and j < 8) or (i < 8 and j >= n - 8) or (i >= n - 8 and j < 8)
            if not corner and rnd.random() < 0.48:
                c.rect(x + j * u, y + i * u, u, u, fill=dark)
    for cx, cy in ((0, 0), (n - 7, 0), (0, n - 7)):
        c.rect(x + cx * u, y + cy * u, 7 * u, 7 * u, fill=dark, r=3)
        c.rect(x + (cx + 1) * u, y + (cy + 1) * u, 5 * u, 5 * u, fill='#ffffff', r=2)
        c.rect(x + (cx + 2) * u, y + (cy + 2) * u, 3 * u, 3 * u, fill=dark, r=1)


# ---------- 12-12：Nimbus 开发者日海报 ----------
def nimbus_devday(path):
    c = Canvas(1200, 1600, '#0d1030', '#3b1f6e', 35)
    c.glow(980, 260, 520, '#ff8a5c', 150)
    c.glow(1080, 180, 300, '#ffd28a', 190)
    c.glow(120, 1380, 560, '#3a6bff', 120)
    for i, r in enumerate((300, 380, 470)):   # 光团外的几圈细环
        c.d.ellipse([(1080 - r) * K, (180 - r) * K, (1080 + r) * K, (180 + r) * K], outline=(255, 255, 255, 46 - i * 12), width=K)
    c.rect(80, 84, 44, 44, fill='#ffffff', r=12)
    c.text(102, 106, 'N', 30, '#1a1440', bold=True, anchor='mm')
    c.text(140, 106, 'NIMBUS  DEVELOPER  DAY  2026', 24, (255, 255, 255, 215), bold=True, anchor='lm')
    c.text(76, 300, '开发者日', 176, '#ffffff', serif=True)
    c.text(84, 520, '上海站', 84, '#ffd9a0', serif=True)
    w = c.text(84, 690, '12.19', 96, '#ffffff', bold=True)
    c.text(84 + w + 28, 716, '周六  13:30 – 18:00', 40, (255, 255, 255, 230))
    c.text(84, 812, '滨江 · 潮汐艺术中心', 40, (255, 255, 255, 230))
    c.line(84, 916, 1116, 916, (255, 255, 255, 70), 2)
    rows = [('13:30', '主题演讲', '让 Agent 连续工作一整天'), ('15:00', '动手工作坊', '用 Nimbus Code 搭一条评测流水线'), ('16:40', '圆桌', '三个人的小团队怎么用好编程 Agent')]
    for i, (t, k, v) in enumerate(rows):
        y = 960 + i * 124
        c.rect(84, y, 1032, 100, fill=(255, 255, 255, 26), r=22, outline=(255, 255, 255, 46))
        c.text(120, y + 50, t, 34, '#ffd9a0', bold=True, anchor='lm')
        c.text(250, y + 50, k, 34, '#ffffff', bold=True, anchor='lm')
        c.text(470, y + 50, v, 32, (255, 255, 255, 220), anchor='lm')
    fake_qr(c, 96, 1372, 168, 'devday')
    c.text(310, 1392, '扫码报名', 44, '#ffffff', bold=True)
    c.text(310, 1458, '12 月 15 日截止 · 审核制 · 免费', 32, (255, 255, 255, 225))
    c.text(310, 1508, '通过后短信通知，名额 600 人', 28, (255, 255, 255, 170))
    c.save(path)


# ---------- 12-12：字幕翻译工具首月的后台截图 ----------
def captionbridge_month1(path):
    c = Canvas(1200, 900, '#f4f5fa')
    c.rect(0, 0, 1200, 84, fill='#ffffff')
    c.line(0, 84, 1200, 84, '#e6e8f0', 1)
    c.rect(36, 22, 40, 40, fill='#5b5bd6', r=11)
    c.text(56, 42, 'C', 24, '#ffffff', bold=True, anchor='mm')
    w = c.text(92, 42, 'CaptionBridge', 26, '#1c1e2b', bold=True, anchor='lm')
    c.text(92 + w + 18, 43, '收入概览', 22, '#8a8fa3', anchor='lm')
    c.rect(930, 22, 234, 40, fill='#f1f2f8', r=10)
    c.text(1047, 42, '11-10 — 12-09 · 首月', 19, '#555a70', anchor='mm')
    stats = [('收入', '$2,318', '上线首月', '#5b5bd6'), ('订单', '412', '年付占 51%', '#1c1e2b'), ('注册 → 付费', '3.1%', '13,290 人注册', '#1c1e2b'), ('退款率', '4.0%', '多为小语种', '#1c1e2b')]
    for i, (k, v, sub, col) in enumerate(stats):
        x = 36 + i * 286
        c.rect(x, 112, 270, 150, fill='#ffffff', r=18, outline='#e6e8f0')
        c.text(x + 24, 136, k, 20, '#8a8fa3')
        c.text(x + 24, 172, v, 50, col, bold=True)
        c.text(x + 24, 232, sub, 17, '#a3a7b8')
    c.rect(36, 286, 1128, 400, fill='#ffffff', r=18, outline='#e6e8f0')
    c.text(60, 310, '每日收入（美元）', 21, '#1c1e2b', bold=True)
    rnd, base_y = random.Random('cb'), 640
    vals = [max(8, 18 + i * 3.6 + rnd.uniform(-22, 30) + (46 if i in (11, 24) else 0)) for i in range(30)]
    for g in range(4):   # 横向参考线
        y = base_y - g * 90
        c.line(100, y, 1140, y, '#eef0f6', 1)
        c.text(88, y, str(g * 50), 15, '#a3a7b8', anchor='rm')
    for i, v in enumerate(vals):
        h = v / 150 * 270
        c.rect(108 + i * 34.4, base_y - h, 22, h, fill='#5b5bd6' if i not in (11, 24) else '#f08c2e', r=5)
    for i, day in ((0, '11-10'), (9, '11-19'), (19, '11-29'), (29, '12-09')):
        c.text(119 + i * 34.4, 656, day, 15, '#a3a7b8', anchor='ma')
    c.rect(880, 306, 12, 12, fill='#f08c2e', r=3)
    c.text(900, 312, '被两个字幕论坛推荐的那两天', 16, '#8a8fa3', anchor='lm')
    c.rect(36, 710, 1128, 154, fill='#ffffff', r=18, outline='#e6e8f0')
    c.text(60, 732, '流量来源', 21, '#1c1e2b', bold=True)
    src, x = [('搜索', 60, '#5b5bd6'), ('直接访问', 22, '#3fa37c'), ('社交媒体', 11, '#f08c2e'), ('其他', 7, '#c5c8d6')], 60
    for i, (name, pct, col) in enumerate(src):
        w = 1080 * pct / 100
        c.rect(x, 778, w - 4, 26, fill=col, r=7)
        c.rect(60 + i * 200, 826, 12, 12, fill=col, r=3)
        c.text(80 + i * 200, 832, f'{name} {pct}%', 18, '#555a70', anchor='lm')
        x += w
    c.save(path)


# ---------- 12-13：Nimbus 订阅调整的官方说明 ----------
def nimbus_notice(path):
    c = Canvas(1200, 900, '#eef0fb', '#f9efe9', 60)
    c.rect(70, 56, 1060, 788, fill='#ffffff', r=28, outline='#e3e5f0')
    c.rect(118, 104, 52, 52, fill='#1a1440', r=14)
    c.text(144, 130, 'N', 32, '#ffffff', bold=True, anchor='mm')
    c.text(188, 118, 'Nimbus', 24, '#1c1e2b', bold=True, anchor='lm')
    c.text(188, 146, '帮助中心 · 公告 · 2026-12-12', 17, '#8a8fa3', anchor='lm')
    c.text(118, 196, 'Nimbus Code 额度调整说明', 44, '#1c1e2b', serif=True)
    c.text(118, 268, '12 月 15 日起，订阅里的编程额度由「5 小时滚动窗口」改为每周发放算力点。', 22, '#555a70')
    cols, y0 = [118, 400, 720], 330
    c.rect(118, y0, 964, 56, fill='#f4f5fb', r=12)
    for x, t in zip(cols, ['订阅档位', '现在', '12 月 15 日起']):
        c.text(x + 24, y0 + 28, t, 20, '#8a8fa3', bold=True, anchor='lm')
    rows = [('Pro', '$20 / 月', '5 小时滚动窗口', '每周 500 点'), ('Max', '$200 / 月', '5 小时滚动窗口（约 20 倍）', '每周 4,000 点')]
    for i, (name, price, old, new) in enumerate(rows):
        y = y0 + 76 + i * 104
        c.text(cols[0] + 24, y + 22, name, 32, '#1c1e2b', bold=True, anchor='lm')
        c.text(cols[0] + 24, y + 60, price, 19, '#8a8fa3', anchor='lm')
        c.text(cols[1] + 24, y + 40, old, 22, '#8a8fa3', anchor='lm')
        c.rect(cols[2] + 24, y + 12, 236, 56, fill='#eeebff', r=14)
        c.text(cols[2] + 142, y + 40, new, 26, '#4b3fc4', bold=True, anchor='mm')
        c.line(118, y + 92, 1082, y + 92, '#eceef5', 1)
    notes = [('价格', '两档月费、年费都不变'), ('折算', '按模型档位折算：旗舰模型耗点约为轻量模型的 5 倍'), ('加购', '当周用完可加购，10 美元 / 500 点，不结转到下周'), ('年付', '12 月 15 日前已是年付的，到期前沿用旧规则')]
    for i, (k, v) in enumerate(notes):
        y = 632 + i * 46
        c.rect(118, y - 15, 64, 30, fill='#f4f5fb', r=8)
        c.text(150, y, k, 17, '#555a70', bold=True, anchor='mm')
        c.text(200, y, v, 21, '#33374a', anchor='lm')
    c.save(path)


# ---------- 12-13：付费墙位置的 A/B 结果 ----------
def paywall_ab(path):
    c = Canvas(1200, 900, '#fbf7f2')
    c.text(64, 56, '付费墙放在哪一步', 46, '#1f1d26', serif=True)
    c.text(64, 126, 'A/B 测试 · 14 天 · 两组各 2,400 名新注册用户', 22, '#8d8996')
    base = 700
    c.line(64, base, 1136, base, '#d9d2ca', 2)
    bars = [('A', '注册后立刻弹出', 2.1, '31%', '#c9c3d6', '#6b6678'), ('B', '用完 3 次免费后再弹', 3.4, '44%', '#6d5bd0', '#6d5bd0')]
    for i, (tag, desc, v, keep, col, tcol) in enumerate(bars):
        x, h = 170 + i * 480, v / 3.4 * 400
        c.rect(x, base - h, 380, h, fill=col, r=20)
        c.rect(x, base - 24, 380, 24, fill=col)
        c.text(x + 190, base - h - 96, f'{v}%', 76, tcol, bold=True, anchor='ma')
        c.text(x + 36, base - 86, tag, 60, '#ffffff', bold=True, anchor='ls')
        c.text(x + 36, base - 36, f'首周留存 {keep}', 24, '#ffffff', anchor='ls')
        c.text(x + 190, base + 28, desc, 28, '#1f1d26', bold=True, anchor='ma')
        c.text(x + 190, base + 72, '注册 → 付费转化', 20, '#8d8996', anchor='ma')
    c.rect(826, 60, 310, 96, fill='#efeaff', r=18)
    c.text(981, 92, 'B 组转化高 62%', 30, '#4b3fc4', bold=True, anchor='mm')
    c.text(981, 132, '客单价两组持平', 20, '#6d5bd0', anchor='mm')
    c.save(path)


# ---------- 12-14：三种应对方案的月成本 ----------
def cost_compare(path):
    c = Canvas(1200, 900, '#11132b', '#231a4a', 30)
    c.glow(1080, 80, 420, '#6d5bd0', 110)
    c.text(64, 54, '额度改规则之后，一个月要花多少', 44, '#ffffff', serif=True)
    c.text(64, 122, '按每周约 5,500 点的重度用量估算 · 群友整理，非官方数字', 21, (255, 255, 255, 165))
    rows = [('A', '留在 Max，不够再加购', '$200 订阅 + 每周加购 3 次', 320, '#ff8a5c', '最省心，最贵'),
            ('B', '降到 Pro，重活交给 Lumen', '$20 订阅 + Lumen 按量约 $95', 115, '#5fd3a8', '便宜，难活要返工'),
            ('C', '退订，用 Kite 接 API 按量', 'Nimbus API 约 $150 + 青杉约 $20', 170, '#8fa2ff', '灵活，账单不封顶')]
    for i, (tag, name, detail, cost, col, note) in enumerate(rows):
        y = 200 + i * 220
        c.rect(64, y, 1072, 190, fill=(255, 255, 255, 18), r=26, outline=(255, 255, 255, 36))
        c.rect(96, y + 34, 60, 60, fill=col, r=18)
        c.text(126, y + 64, tag, 36, '#11132b', bold=True, anchor='mm')
        c.text(180, y + 50, name, 32, '#ffffff', bold=True, anchor='lm')
        c.text(180, y + 92, detail, 21, (255, 255, 255, 170), anchor='lm')
        c.rect(96, y + 132, 760, 22, fill=(255, 255, 255, 26), r=11)
        c.rect(96, y + 132, 760 * cost / 320, 22, fill=col, r=11)
        c.text(1100, y + 60, f'${cost}', 62, col, bold=True, anchor='rm')
        c.text(1100, y + 112, '每月', 20, (255, 255, 255, 150), anchor='rm')
        c.text(1100, y + 146, note, 20, (255, 255, 255, 200), anchor='rm')
    c.save(path)


# ---------- 12-14：青杉黑客松海报 ----------
def qingshan_hackathon(path):
    c = Canvas(1200, 1600, '#062a26', '#0f5a44', 20)
    c.glow(260, 300, 560, '#b8f27c', 120)
    c.glow(1040, 1300, 520, '#1fd1a5', 110)
    rnd = random.Random('qs')
    for _ in range(46):   # 一片疏密不一的竖线，像杉树林
        x, h = rnd.uniform(40, 1160), rnd.uniform(120, 520)
        c.line(x, 1600, x, 1600 - h, (255, 255, 255, rnd.randint(14, 44)), rnd.choice((2, 3, 5)))
    c.rect(80, 84, 150, 46, fill=(255, 255, 255, 34), r=23, outline=(255, 255, 255, 80))
    c.text(155, 107, '青杉智能', 24, '#ffffff', bold=True, anchor='mm')
    c.text(1120, 107, 'QINGSHAN HACKATHON · WINTER 2026', 22, (255, 255, 255, 200), bold=True, anchor='rm')
    c.text(76, 250, '青杉黑客松', 168, '#ffffff', serif=True)
    c.text(84, 470, '杭州 · 48 小时', 84, '#d7ff9e', serif=True)
    c.text(84, 640, '做一个能自己连续干活的 Agent', 46, (255, 255, 255, 235))
    c.text(84, 760, '12.19 – 12.20', 92, '#ffffff', bold=True)
    c.text(84, 880, '西溪 · 杉屿创新园 3 号楼', 38, (255, 255, 255, 225))
    cards = [('奖金池', '20 万元'), ('每队', '1 – 4 人'), ('每队算力券', '5 亿 token')]
    for i, (k, v) in enumerate(cards):
        x = 84 + i * 350
        c.rect(x, 1000, 326, 170, fill=(255, 255, 255, 28), r=26, outline=(255, 255, 255, 60))
        c.text(x + 30, 1030, k, 26, (255, 255, 255, 190))
        c.text(x + 30, 1078, v, 46, '#d7ff9e', bold=True)
    c.line(84, 1250, 1116, 1250, (255, 255, 255, 70), 2)
    fake_qr(c, 96, 1326, 180, 'qingshan', dark='#073a30')
    c.text(326, 1346, '报名 12 月 17 日截止', 46, '#ffffff', bold=True)
    c.text(326, 1420, '扫码填表 · 组委会 24 小时内回复', 30, (255, 255, 255, 225))
    c.text(326, 1470, '不限模型，决赛作品须现场演示', 28, (255, 255, 255, 170))
    c.save(path)


IMAGES = {'nimbus-devday.jpg': nimbus_devday, 'captionbridge-month1.jpg': captionbridge_month1, 'nimbus-notice.jpg': nimbus_notice,
          'paywall-ab.jpg': paywall_ab, 'cost-compare.jpg': cost_compare, 'qingshan-hackathon.jpg': qingshan_hackathon}


def avatar(name, path):
    """渐变色块头像：两种相近的颜色斜着渐变，上面叠一两个半透明的圆。同一个名字每次画出来一样。"""
    rnd = random.Random(hashlib.md5(name.encode()).hexdigest())
    h = rnd.random()
    rgb = lambda hh, l, s: '#%02x%02x%02x' % tuple(int(v * 255) for v in colorsys.hls_to_rgb(hh % 1, l, s))
    n = 128
    c = Canvas(n, n, rgb(h, 0.66, 0.72), rgb(h + rnd.choice((0.08, 0.12, -0.1, 0.45)), 0.48, 0.62), rnd.choice((30, 45, 120, 150)))
    c.circle(rnd.uniform(20, 108), rnd.uniform(60, 120), rnd.uniform(36, 60), (255, 255, 255, 70))
    c.circle(rnd.uniform(30, 100), rnd.uniform(10, 50), rnd.uniform(14, 26), (255, 255, 255, 110))
    c.save(path, quality=88)
