import re, collections
import pymupdf
PHRASE_FZLTZHUNHK = {"ÿ": " ", "$)A3(&": "CHARGE", "J(FPSHF": "iGeorge"}   # ÿ 按用户校对处理为空格

# ---------------------------------------------------------------- 字形映射（PDF 字体编码表损坏）
GLYPH = {
 0x1CFF:"染",0x49EE:"铁",0x381C:"苯",0x4536:"逊",0x011C:"Ⅺ",0x011D:"Ⅻ",0x0972:"呆",0x425B:"贮",
 0x1CD7:"枫",0x035F:"串",0x3CA3:"蝶",0x0991:"呤",0x2F1C:"积",0x0F2F:"娃",0x4258:"贫",0x3607:"胚",
 0x0923:"叶",0x2A5F:"甲",0x36A7:"腺",0x07CC:"功",0x06FC:"减",0x452D:"退",0x1CAC:"板",0x113E:"少",
 0x24FE:"濒",0x469B:"酮",0x0346:"丙",0x0D27:"基",0x2BC5:"皙",0x34CC:"羟",0x3627:"胺",0x4173:"豆",
 0x27E3:"状",0x0905:"变",0x4178:"豌",0x0924:"别",0x353D:"耐",0x1CC9:"果",0x1B2E:"昂",0x4261:"贵",
 0x469D:"酰",0x3628:"胼",0x3609:"胝",0x379F:"色",0x286B:"猿",0x30C1:"箕",0x3894:"荧",0x1C6F:"杂",
 0x08A2:"卵",0x130F:"巢",0x379C:"全",0x2D1B:"矮",0x4BF9:"雌",0x2DDC:"碰",0x19CA:"撞",0x03D9:"亭",
 0x38E4:"获",0x14C4:"得",0x17FC:"拐",0x1C82:"杖",0x2C54:"眨",0x1090:"季",0x0670:"元",0x0DC5:"墙",
 0x1C8C:"束",0x0504:"捕",0x1D00:"柔",0x4584:"遗",0x044D:"传",0x454D:"造",0x418E:"象",0x2B98:"癫",
 0x2B18:"痫",0x35B9:"肌",0x2B79:"癌",0x1096:"双",0x33F1:"印",0x089D:"记",0x40DD:"相",0x2C25:"关",
 0x2285:"浙",0x0F00:"委",0x043E:"休",0x0678:"克",0x06F8:"凋",0x2847:"猛",0x40FD:"称",0x177A:"才",
 0x06A4:"具",0x3640:"脓",0x08F8:"友",0x17F2:"拆",0x290D:"珠",0x15F7:"惊",0x08D2:"厥",0x1B5C:"呈",
 0x108C:"孟",0x14E4:"德",0x4A09:"铜",0x3A0A:"蓝",0x2BDB:"皮",0x3633:"脆",0x4A46:"锚",
 0x0104:"“",0x0105:"”",0x1780:"打",0x0728:"击",0x4121:"说",
 0x0A34:"唇",0x369A:"腭",0x3DEF:"裂",0x033E:"特",0x4B78:"殊",   # 后 5 个按用户手动校对补入
}
WHITELIST = set("䓬")

def char_ok(ch):
    o = ord(ch)
    if ch in WHITELIST: return True
    return (0x20 <= o <= 0x7E or 0x4E00 <= o <= 0x9FFF or 0x3000 <= o <= 0x303F or 0xFF00 <= o <= 0xFFEF
            or 0x0370 <= o <= 0x03FF or 0x2000 <= o <= 0x206F or 0x2070 <= o <= 0x209F
            or 0x2100 <= o <= 0x22FF or 0x2460 <= o <= 0x24FF or 0x25A0 <= o <= 0x25FF
            or 0x3200 <= o <= 0x32FF or 0x00B0 <= o <= 0x00BF or 0x00C0 <= o <= 0x00FE)

SUP = str.maketrans("0123456789+-−=()nm", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾ⁿᵐ")
SUB = str.maketrans("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")
CJK = r"一-鿿　-〿＀-￯"
TERM = tuple("。！？；：）」』”】…")

def page_spans(page):
    out = []
    D, R = page.get_text("dict")["blocks"], page.get_text("rawdict")["blocks"]
    for b, rb in zip(D, R):                      # dict 保留组合符号（如 U+035F），rawdict 给逐字坐标
        if b.get("type") != 0: continue
        for l, rl in zip(b["lines"], rb["lines"]):
            for s, rs in zip(l["spans"], rl["spans"]):
                chars = [(c["c"], c["bbox"][0], c["bbox"][2]) for c in rs["chars"]]
                text = s["text"]
                if not text.strip(): continue
                bb = pymupdf.Rect(s["bbox"])
                out.append(dict(text=text, size=round(s["size"], 1), font=s["font"], color=s["color"], chars=chars,
                                bbox=bb, oy=bb.y1))   # 用底边归行：部分 PDF 上标后的基线坐标有偏移
    return out

def restore_combining(page, spans):
    """PDF 里个别缺字被编成组合附加符号（如 U+035F=串、U+08F8=友），dict/rawdict 会丢掉，
    按词提取（words）里还在：找到它前面那个字所在的 span，把它插回去。"""
    import unicodedata
    for w in page.get_text("words"):
        wt = w[4]
        for i, ch in enumerate(wt):
            if unicodedata.category(ch) != "Mn" or ord(ch) not in GLYPH or i == 0: continue
            prev = wt[i - 1]
            cands = [s for s in spans if s["bbox"].y0 < w[3] and s["bbox"].y1 > w[1]
                     and s["bbox"].x0 <= w[2] + 1 and s["bbox"].x1 >= w[0] - 1 and prev in s["text"]]
            if not cands: continue
            s = max(cands, key=lambda s: s["bbox"].x1)
            k = s["text"].rfind(prev) + 1
            if ch not in s["text"][k:k + 1]:
                s["text"] = s["text"][:k] + ch + s["text"][k:]
    return spans

def split_at(spans, bounds):
    """把横跨列线的 span 按逐字坐标切开（PDF 有时把两列文字排成一段）。"""
    out = []
    for s in spans:
        cuts = [b for b in bounds if s["bbox"].x0 + 2 < b < s["bbox"].x1 - 2]
        if not cuts: out.append(s); continue
        groups = collections.defaultdict(list)
        for ch, x0, x1 in s["chars"]:
            groups[sum(1 for b in cuts if (x0 + x1) / 2 > b)].append((ch, x0, x1))
        for g in sorted(groups):
            cs = groups[g]; txt = "".join(c[0] for c in cs)
            if not txt.strip(): continue
            bb = pymupdf.Rect(cs[0][1], s["bbox"].y0, cs[-1][2], s["bbox"].y1)
            out.append(dict(s, text=txt, chars=cs, bbox=bb))
    return out


def build_lines(spans, gap=2.0):
    big = sorted([s for s in spans if s["size"] >= 6.5], key=lambda s: s["bbox"].x0)
    small = [s for s in spans if s["size"] < 6.5]
    lines = []
    for s in big:
        best = None
        for L in lines:
            dx = s["bbox"].x0 - L["x1"]
            same_size = abs(L["size"] - s["size"]) < 0.6
            # 字号相同：间距 ≤ gap×字号 归一行；字号不同（如正文里 8.7pt 的 ⅩⅢ）：须紧挨着才归一行
            ov = min(L["sy1"], s["bbox"].y1) - max(L["sy0"], s["bbox"].y0)
            if ov >= 0.5 * min(L["sy1"] - L["sy0"], s["bbox"].height) and s["bbox"].x0 > L["x0"] - 1 and \
               (dx <= gap * s["size"] if same_size else dx <= 1.5):
                best = L; break
        if best is None:
            lines.append(dict(oy=s["oy"], spans=[s], x0=s["bbox"].x0, x1=s["bbox"].x1, size=s["size"],
                              sy0=s["bbox"].y0, sy1=s["bbox"].y1))
        else:
            best["spans"].append(s); best["x1"] = max(best["x1"], s["bbox"].x1)
    for L in lines:                                   # 行基线取众数，不受个别偏移的字框影响
        L["oy"] = collections.Counter(round(s["bbox"].y1, 1) for s in L["spans"]).most_common(1)[0][0]
    for s in small:                                   # 上下标挂到宿主行
        host, dist = None, 1e9
        for L in lines:
            if s["bbox"].x1 >= L["x0"] - 3 and s["bbox"].x0 <= L["x1"] + 1.5 * L["size"] and \
               L["oy"] - 1.2 * L["size"] <= s["oy"] <= L["oy"] + 0.6 * L["size"]:
                d = abs(s["oy"] - L["oy"])
                if d < dist: host, dist = L, d
        if host is None:
            lines.append(dict(oy=s["oy"], spans=[s], x0=s["bbox"].x0, x1=s["bbox"].x1, size=s["size"]))
            continue
        s["script"] = "sup" if s["oy"] < host["oy"] - 1.0 else ("sub" if s["oy"] > host["oy"] + 0.3 else None)
        host["spans"].append(s); host["x1"] = max(host["x1"], s["bbox"].x1)
    for L in lines:
        L["spans"].sort(key=lambda s: s["bbox"].x0)
        mains = [s for s in L["spans"] if s["size"] >= 6.5] or L["spans"]
        L["size"] = collections.Counter(s["size"] for s in mains for _ in s["text"]).most_common(1)[0][0]
        L["font"] = mains[0]["font"]; L["color"] = mains[0]["color"]
        L["y0"] = min(s["bbox"].y0 for s in mains); L["y1"] = max(s["bbox"].y1 for s in mains)
        L["x0"] = min(s["bbox"].x0 for s in L["spans"])
    return sorted(lines, key=lambda L: (round(L["y1"]), L["x0"]))   # 按底边排序（上标会拉高 y0）

class Log:
    def __init__(self): self.d = collections.defaultdict(list)
    def add(self, k, v): self.d[k].append(v)

def span_text(s, log, pno):
    t = s["text"]
    if "FZLTHK" in s["font"]:                     # 该字体里 × 被编成 f
        t = re.sub(r"f(?=10)", "×", t)
    if "FZLTZHUNHK" in s["font"]:                 # 该字体里部分英文/数字整体偏移 0x1F
        for k, v in PHRASE_FZLTZHUNHK.items():
            if k in t:
                t = t.replace(k, v); log.add("字形·按规则推断", f"p{pno} {k!r} → {v}")
        t = "".join(chr(ord(ch) + 0x1F) if ord(ch) < 0x20 else ch for ch in t)
    out = []
    for ch in t:
        o = ord(ch)
        if o in GLYPH: out.append(GLYPH[o])
        elif char_ok(ch): out.append(ch)
        else:
            out.append("�"); log.add("未识别字形", f"p{pno} U+{o:04X}  …{t[:20]}…")
    t = "".join(out)
    sc = s.get("script")
    if sc:
        raw = t.strip()
        conv = raw.translate(SUP if sc == "sup" else SUB)
        if any(c in "0123456789+-=()−n" for c in raw) and all(c not in "0123456789+-=()−" for c in conv):
            log.add("上下标", f"p{pno} {'上标' if sc=='sup' else '下标'} {raw!r} → {conv}")
            return conv
        tag = "sup" if sc == "sup" else "sub"
        log.add("上下标", f"p{pno} {'上标' if sc=='sup' else '下标'} {raw!r} → <{tag}>（非数字）")
        return f"<{tag}>{raw}</{tag}>"
    return t

def norm_space(t):
    t = re.sub(r"[ 　 \t]", " ", t)
    t = re.sub(r" {2,}", " ", t)
    t = re.sub(rf"(?<=[{CJK}]) (?=[{CJK}])", "", t)
    return t.strip()

def join_text(a, b):
    if not a: return b
    if not b: return a
    if re.match(r"[A-Za-z0-9]", a[-1]) and re.match(r"[A-Za-z]", b[0]): return a + " " + b
    return a + b

def line_text(L, log, pno):
    out, prev = "", None
    for s in L["spans"]:
        t = span_text(s, log, pno)
        if prev is not None and s["bbox"].x0 - prev["bbox"].x1 > 0.25 * prev["size"] and out and not out.endswith(" "):
            if re.match(r"[A-Za-z0-9]", out[-1]) and re.match(r"[A-Za-z0-9]", t.lstrip()[:1] or "x"):
                out += " "
        out += t; prev = s
    return norm_space(out)

# ---------------------------------------------------------------- 表格（三线表）
def hlines(page):
    segs = []
    for d in page.get_drawings():
        w = d.get("width") or 0
        for it in d["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
                if abs(a.y - b.y) < 0.6 and abs(a.x - b.x) > 20:
                    segs.append([(a.y + b.y) / 2, min(a.x, b.x), max(a.x, b.x), w])
            elif it[0] == "re":
                r = it[1]
                if r.height < 1.5 and r.width > 20:
                    segs.append([r.y0 + r.height / 2, r.x0, r.x1, max(w, r.height)])
    segs.sort()
    rows = []
    for y, x0, x1, w in segs:
        if rows and abs(rows[-1]["y"] - y) < 0.8:
            R = rows[-1]; R["segs"].append((x0, x1)); R["x0"] = min(R["x0"], x0); R["x1"] = max(R["x1"], x1); R["w"] = max(R["w"], w)
        else:
            rows.append(dict(y=y, segs=[(x0, x1)], x0=x0, x1=x1, w=w))
    for R in rows: R["thick"] = R["w"] >= 0.6
    return rows

