import sys, re, json, pathlib, collections, unicodedata
from ._lib import *                # GLYPH、build_lines、line_text、span_text、hlines 等
import pymupdf

BLUE = 0x00AEEF
CIRC = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"
PHRASE = {"苯二氮析": "苯二氮䓬",        # PDF 把“䓬”编成了正常汉字“析”
          "叼多糖": "黏多糖",              # “黏”编成了“叼”
          "pegWaliase-pRp[": "pegvaliase-pqpz"}   # 黑体里个别字母偏移 0x1F
RANK_NAME = {-1: "章", 0: "节", 1: "一、", 1.5: "居中小标题", 2: "【】", 3: "（一）", 4: "1.", 5: "（1）", 6: "1）", 7: "①"}
OPEN_PUNCT = "（(“‘《【〔[<＜＞≤≥"

def fam(font): return font.split("--")[0].split("+")[-1]

# ---------------------------------------------------------------- 表格区域（只用来整块删除）
def table_zones(page, lines, log, pno):
    H = hlines(page); zones = []
    for L in lines:
        t = "".join(s["text"] for s in L["spans"]).strip()
        if L["size"] < 9.6 and re.match(r"^(表\s*\d+\s*-\s*\d+|续表)", t):
            tops = [R for R in H if R["thick"] and 0 <= R["y"] - L["y1"] < 30]
            if not tops: continue
            top = min(tops, key=lambda R: R["y"])
            bots = [R for R in H if R["thick"] and R["y"] > top["y"] + 5 and R["x0"] <= top["x0"] + 5 and R["x1"] >= top["x1"] - 5]
            bot = min(bots, key=lambda R: R["y"])["y"] if bots else page.rect.height - 50
            zones.append((top["x0"] - 5, L["y0"] - 2, top["x1"] + 5, bot + 1))
            log.add("删除·表格", f"p{pno} {norm_space(t)[:40]}" + ("（续下页）" if not bots else ""))
    return zones

def in_zone(L, zones):
    cx, cy = (L["x0"] + L["x1"]) / 2, (L["y0"] + L["y1"]) / 2
    return any(x0 <= cx <= x1 and y0 <= cy <= y1 for x0, y0, x1, y1 in zones)

# ---------------------------------------------------------------- 行分类
def head_split(L):
    """标题行：取与首个 span 同样式的前缀为标题，其余（同一行里的正文）另起段。"""
    m0 = next(s for s in L["spans"] if s["size"] >= 6.5)
    key = (m0["color"], m0["size"])                  # 只看颜色+字号：标题里的“-”等用的是 Times 字体
    head, rest, in_head = [], [], True
    for s in L["spans"]:
        same = s["color"] == key[0] and (abs(s["size"] - key[1]) < 0.6 or len(s["text"].strip()) <= 1) or s["size"] < 6.5
        if fam(s["font"]) == "FZSSK" and fam(m0["font"]) != "FZSSK" and len(s["text"].strip()) > 1 \
                and abs(s["size"] - key[1]) >= 0.3:
            same = False                             # 宋体且字号与标题不同 → 正文开始（内科（一）10.5pt、正文 10pt）；
                                                     # 儿科标题里同字号的宋体英文注释（11pt）仍属标题
        if in_head and same: head.append(s)
        else: in_head = False; rest.append(s)
    return head, rest

def classify(L, t, para_start, centered=False):
    s0 = next(s for s in L["spans"] if s["size"] >= 6.5)
    f, z, c = fam(s0["font"]), L["size"], s0["color"]
    if f == "FZKTK": return "author"
    if f == "FZLTXHK": return "marker"
    if z >= 20: return "chapter"
    if f == "FZLTZCHK" and 12.5 <= z <= 13.5: return 0
    if c == BLUE and f == "FZLTZHUNHK" and 11.5 <= z <= 12.5: return 1
    if c == BLUE and f == "FZLTXIHK": return 1
    if f == "FZLTHK" and 10.5 <= z <= 11.5: return 2 if c == BLUE else 3
    # 通用规则（不限字号）：段首为标题字体（非正文宋体）+ 蓝色 +【 → 【】；+ 黑色 +（一） → （一）
    # 儿科学：【】FZLTHK 11pt、（一）FZLTHK 11pt；内科学/外科学：【】FZLTHK 10pt、（一）FZZYSK1 10.5pt
    if f != "FZSSK" and c == BLUE and t.startswith("【"): return 2
    if f != "FZSSK" and c != BLUE and re.match(r"[（(][一二三四五六七八九十]+[）)]", t): return 3
    # 居中小标题（内科学 FZZYSK1 10.5pt 黑色，无编号，如“房室结折返性心动过速”）：介于 一、 与 【】 之间
    if centered and f != "FZSSK" and c != BLUE and 9.6 <= z <= 11.5 \
            and not re.match(r"[（(\[【]|\d|[一二三四五六七八九十]+、|第[一二三四五六七八九十百]+[章节]", t) and t[:1] not in CIRC:
        return 1.5
    if f == "FZLTHK" and 9.5 <= z <= 10.5 and re.match(r"\d{1,2}\s*\.(?!\d)", t): return 4
    if para_start:
        if re.match(r"\d{1,2}\s*\.(?!\d)", t): return 4
        if re.match(r"[（(]\d{1,2}[）)]", t): return 5
        if re.match(r"\d{1,2}[）)]", t): return 6
        if t[:1] in CIRC: return 7
    return "line"

# ---------------------------------------------------------------- md → json（-json）
HEAD_NUM = r"^(第[一二三四五六七八九十百]+[章节]\s*\|\s*|[一二三四五六七八九十]+、\s*|[（(][一二三四五六七八九十]+[）)]\s*)"

def md_to_json(md, log):
    """每种疾病一个字段。
    1. 下面直接有【】的标题是疾病（不论它是节、一、还是（一））；
    2. 按块补全：在节、一、等块标题（不含章）下，与疾病或大类（含疾病的标题，如“四、房室交界区相关的折返性心动过速”）
       同级的其他标题，即使没有【】也算疾病；
    3. 整节都没有【】：节下各子标题都算疾病（节无子标题则节本身算）；节名含“概述/总论”的不收。
    值：{"路径": 上级标题链（含疾病本身）, "概述": 疾病标题到第一个【】之间的内容（无【】的疾病为全部内容）,
         "<【】名>": 该【】下的全部内容（md）}"""
    lines = md.split("\n")
    heads = []                                           # (行号, 级数, 标题)
    for i, ln in enumerate(lines):
        m = re.match(r"(#{1,6}) (.*)", ln)
        if m: heads.append((i, len(m.group(1)), m.group(2).strip()))
    N = len(heads)
    def body(a, b): return "\n".join(lines[a:b]).strip()
    def end_k(k):                                        # 第 k 个标题管辖的最后一个标题下标（不含）
        return next((j for j in range(k + 1, N) if heads[j][1] <= heads[k][1]), N)
    def end_line(k): e = end_k(k); return heads[e][0] if e < N else len(lines)
    parent = []
    for k in range(N):
        parent.append(next((j for j in range(k - 1, -1, -1) if heads[j][1] < heads[k][1]), None))
    kids = collections.defaultdict(list)
    for k, p in enumerate(parent): kids[p].append(k)
    is_sub = lambda k: heads[k][2].startswith("【") and not heads[k][2].startswith("【附")
    is_chapter = lambda k: re.match(r"第[一二三四五六七八九十百]+章", heads[k][2]) is not None
    dis = {k for k in range(N) if not is_sub(k) and any(is_sub(j) for j in kids[k])}
    extra = set()
    has_dis = lambda j: any(x in dis or x in extra for x in range(j, end_k(j)))
    changed = True
    while changed:                                       # 按块补全：疾病或大类（含疾病）的同级标题，自身不含疾病的也算疾病
        changed = False
        for k in range(N):
            if is_sub(k) or not has_dis(k): continue
            p = parent[k]
            if p is None or is_chapter(p): continue
            for j in kids[p]:
                if is_sub(j) or heads[j][1] != heads[k][1] or has_dis(j): continue
                extra.add(j); changed = True
    # 整节都没有【】（如“继发性高血压”下的 一、二、三）：节下的各子标题都算疾病；节本身无子标题则节算一种疾病。
    # 节名含“概述/总论”的不收（其下是知识点，不是疾病）
    found = dis | extra
    for k in range(N):
        if is_sub(k) or is_chapter(k) or not (parent[k] is None or is_chapter(parent[k])): continue
        if re.search(r"概述|总论|概論|總論", heads[k][2]): continue
        if any(x in found for x in range(k, end_k(k))): continue
        ch = [j for j in kids[k] if not is_sub(j)]
        extra.update(ch or [k])
    out, covered = {}, []
    for k in sorted(dis | extra):
        i, lv, t = heads[k]
        path = [t]; p = parent[k]
        while p is not None: path.insert(0, heads[p][2]); p = parent[p]
        name = re.sub(HEAD_NUM, "", t).strip() or t
        key = name
        if key in out:                                   # 重名：加上一级标题区分
            key = f"{name}（{re.sub(HEAD_NUM, '', path[-2]).strip() if len(path) > 1 else k}）"
            log.add("JSON·疾病重名", f"{name} → {key}")
        d = {"路径": path}
        subs = [j for j in kids[k] if is_sub(j)]
        intro = body(i + 1, heads[subs[0]][0] if subs else end_line(k))
        if intro: d["概述"] = intro
        for j in subs:
            sub = heads[j][2].strip("【】 ").strip() or heads[j][2]
            sk, n = sub, 2
            while sk in d: sk = f"{sub}{n}"; n += 1
            d[sk] = body(heads[j][0] + 1, end_line(j))
        if subs:
            others = [heads[j][2] for j in kids[k] if not is_sub(j) and j > subs[0]]
            if others: log.add("JSON·【】之后的非【】标题（内容不在 json 中）", f"{name}：" + "、".join(others))
        else:
            log.add("JSON·按块补入（无【】）", " > ".join(path[1:]))
        out[key] = d; covered.append((k, end_k(k)))
    for k in range(N):                                   # 仍未收录的末级标题
        leaf = k + 1 == N or heads[k + 1][1] <= heads[k][1]
        if leaf and not is_sub(k) and not any(a <= k < b for a, b in covered):
            log.add("JSON·未收录（不在任何疾病内）", heads[k][2])
    if not out: log.add("待核·JSON未识别到疾病", "md 中没有【】标题")
    return out

# ---------------------------------------------------------------- 主流程
def convert(pdf_path, md_path, log_path, whole=False, json_path=None):
    """whole=True（-w）：输入为整章，保留章标题（#）及全部各节；否则只保留第一节。"""
    doc = pymupdf.open(pdf_path); log = Log()
    blocks = []          # dict(kind="h"/"p", rank, text, bold)
    para = None; page_turn = False; left_by_parity = {}; right_by_parity = {}
    def close():
        nonlocal para
        if para: blocks.append(para); para = None
    for pno0, page in enumerate(doc):
        pno = pno0 + 1; Hh = page.rect.height
        spans = restore_combining(page, page_spans(page))
        lines = build_lines(spans)
        zones = table_zones(page, lines, log, pno)
        imgs = [pymupdf.Rect(i["bbox"]) for i in page.get_image_info() if pymupdf.Rect(i["bbox"]).width > 15]
        # 正文左边界：正文字体 10pt、非开括号开头、出现 ≥3 次的最小 x
        body = [L for L in lines if 9.5 <= L["size"] <= 10.5 and fam(L["font"]) == "FZSSK"
                and "".join(s["text"] for s in L["spans"]).lstrip()[:1] not in OPEN_PUNCT]
        cnt = collections.Counter(round(L["x0"]) for L in body)
        cand = [x for x, n in cnt.items() if n >= 3]
        cnt_all = collections.Counter(round(L["x0"]) for L in lines if 9.5 <= L["size"] <= 10.5)
        if cand: left = min(cand); left_by_parity[pno % 2] = left
        else: left = left_by_parity.get(pno % 2, min(cnt) if cnt else 0)
        # 正文右边界（版心右缘）：正文行 x1 的最大值，用来判断“居中”
        if body: right = max(L["x1"] for L in body); right_by_parity[pno % 2] = right
        else: right = right_by_parity.get(pno % 2, page.rect.width - left)
        mid = (left + right) / 2
        page_turn = True
        for L in lines:
            t = line_text(L, log, pno)
            if not t: continue
            if L["y1"] < 50 or L["y0"] > Hh - 50: log.add("删除·页眉页脚", f"p{pno} {t}"); continue
            if in_zone(L, zones): continue
            cx, cy = (L["x0"] + L["x1"]) / 2, (L["y0"] + L["y1"]) / 2
            if any(r.x0 - 2 <= cx <= r.x1 + 2 and r.y0 - 2 <= cy <= r.y1 + 2 for r in imgs) \
                    and not (whole and L["size"] >= 20):    # 章标题压在章首底图上，整章模式要保留
                log.add("删除·图内文字", f"p{pno} {t}"); continue
            if L["size"] < 9.6:
                log.add("删除·图注" if re.match(r"^图\s*\d", t) else "删除·小字（图例/表注等）", f"p{pno} [{L['size']}pt] {t}")
                continue
            dx = L["x0"] - left
            if dx > 26:                                 # 图片旁绕排的窄栏：以本栏左边界为准
                loc = [x for x, n in cnt_all.items() if n >= 2 and -1 <= L["x0"] - x <= 26 and x > left + 26]   # x 是取整后的值，留 1pt 余量
                if loc: dx = L["x0"] - min(loc)
            centered = abs((L["x0"] + L["x1"]) / 2 - mid) < 20 and L["x0"] - left > 40
            k = classify(L, t, 14 <= dx <= 26, centered)
            if k == "chapter" and whole:                # 整章模式：章号与章名（可能分几行）合成一个章标题
                close(); prev = blocks[-1] if blocks else None
                if prev and prev["kind"] == "h" and prev["rank"] == -1 and prev["pno"] == pno:
                    prev["parts"].append(t); prev["y1"] = L["y1"]
                else:
                    blocks.append(dict(kind="h", rank=-1, parts=[t], text="", y1=L["y1"], pno=pno))
                page_turn = False; continue
            if k in ("author", "marker", "chapter"):
                log.add({"author": "删除·作者署名", "marker": "删除·标记", "chapter": "删除·章标题"}[k], f"p{pno} {t}")
                continue
            if isinstance(k, (int, float)) and k <= 3:                # 标题（1.5 = 居中小标题）
                hs, rest = (L["spans"], []) if k in (0, 1.5) else head_split(L)   # 节标题、居中小标题整行都是标题
                ht = line_text(dict(L, spans=hs), log, pno)
                prev = para if para else (blocks[-1] if blocks else None)
                mk = {0: r"第[一二三四五六七八九十]+节", 1: r"[一二三四五六七八九十]+、|【附", 1.5: r"(?!)", 2: r"【", 3: r"[（(][一二三四五六七八九十]+[）)]"}[k]
                if para is None and prev and prev["kind"] == "h" and prev["rank"] == k and not re.match(mk, ht) \
                        and L["y0"] - prev["y1"] < 1.8 * L["size"]:
                    prev["text"] = join_text(prev["text"], ht); prev["y1"] = L["y1"]   # 标题折行
                    log.add("标题折行合并", f"p{pno} {prev['text'][:30]}")
                else:
                    close(); blocks.append(dict(kind="h", rank=k, text=ht, y1=L["y1"], pno=pno))
                if rest:
                    rt = line_text(dict(L, spans=rest), log, pno)
                    if rt: para = dict(kind="p", rank=None, text=rt, bold="", bold_open=False, pno=pno)
                page_turn = False; continue
            # 正文行
            bold, bold_all = "", False
            if k == 4:
                bs = []
                for s in L["spans"]:                     # 加粗标题：到第一个正文字体（宋体）为止
                    if fam(s["font"]) != "FZSSK" or s["size"] < 6.5: bs.append(s)
                    else: break
                bold = line_text(dict(L, spans=bs), log, pno); bold_all = len(bs) == len(L["spans"])
            if isinstance(k, int): start = True
            elif 14 <= dx <= 26: start = True
            elif abs(dx) < 6: start = para is None
            else:
                start = para is None or para["text"].endswith(TERM)
                log.add("待核·缩进不明确", f"p{pno} 缩进{dx:.0f}pt → {'新段' if start else '续行'}：{t[:30]}")
            if start:
                close()
                para = dict(kind="p", rank=k if isinstance(k, int) else None, text=t, bold=bold, bold_open=bold_all, pno=pno)
            else:
                if page_turn: log.add("段落跨页续接", f"p{pno} …{para['text'][-12:]} ⟶ {t[:12]}…")
                if para["bold_open"]:
                    bs = []
                    for s in L["spans"]:
                        if fam(s["font"]) != "FZSSK" or s["size"] < 6.5: bs.append(s)
                        else: break
                    if bs: para["bold"] = join_text(para["bold"], line_text(dict(L, spans=bs), log, pno))
                    para["bold_open"] = len(bs) == len(L["spans"])
                para["text"] = join_text(para["text"], t)
            page_turn = False
    close()
    for b in blocks:                                    # 章标题：“第X章 | 章名”
        if b["kind"] == "h" and b["rank"] == -1:
            raw = norm_space(" ".join(b.pop("parts")))
            m = re.match(r"(第[一二三四五六七八九十百]+章)\s*[|｜]?\s*(.*)", raw)
            title = re.sub(r"\s+", "", m.group(2)) if m else raw
            b["text"] = f"{m.group(1)} | {title}" if m and title else raw
    if whole:
        # 只保留本章：第一个章标题起，到下一个章标题（若有）为止
        chs = [i for i, b in enumerate(blocks) if b["kind"] == "h" and b["rank"] == -1]
        if chs:
            i0, i1 = chs[0], (chs[1] if len(chs) > 1 else len(blocks))
            for b in blocks[:i0] + blocks[i1:]: log.add("删除·不属于本章", f"p{b['pno']} {b['text'][:40]}")
            blocks = blocks[i0:i1]
        else:
            log.add("待核·未找到章标题", "整篇保留")
        if not any(b["kind"] == "h" and b["rank"] == 0 for b in blocks):
            log.add("待核·本章无节标题", "各级标题直接挂在章下")
    else:
        # 只保留本节
        secs = [i for i, b in enumerate(blocks) if b["kind"] == "h" and b["rank"] == 0]
        if secs:
            i0, i1 = secs[0], (secs[1] if len(secs) > 1 else len(blocks))
            for b in blocks[:i0] + blocks[i1:]: log.add("删除·不属于本节", f"p{b['pno']} {b['text'][:40]}")
            blocks = blocks[i0:i1]
        else:
            log.add("待核·未找到节标题", "整篇保留")
    # 【】与（一）的上下级按块决定：默认【】在上（内科：疾病下直接【病因】【临床表现】…，其下再分（一）（二））；
    # 若块内（一）先于【】出现（眼科/甲状腺炎：大类下按（一）（二）分疾病，每个疾病下再列【】），
    # 则本块内（一）在上、【】在下。块 = 章、节、一、、居中小标题（rank ≤ 1.5）各自管辖的范围。
    for b in blocks:
        if b["kind"] == "h": b["name"] = RANK_NAME[b["rank"]]
    seg = []
    for b in blocks + [None]:
        if b is None or b["kind"] == "h" and b["rank"] <= 1.5:
            hs = [x for x in seg if x["kind"] == "h" and x["rank"] in (2, 3)]
            if hs and hs[0]["rank"] == 3 and any(x["rank"] == 2 for x in hs):
                for x in hs: x["rank"] = 5 - x["rank"]          # 2 ↔ 3
                log.add("层级·（一）在【】之上", f"p{hs[0]['pno']} {hs[0]['text'][:30]}")
            seg = []
        else:
            seg.append(b)
    # 渲染
    out, stack, cnt = [], [], collections.Counter()
    def emit_head(r, text, name=None):
        while stack and stack[-1][0] >= r: stack.pop()
        d = 1 + sum(1 for e in stack if e[1] == "h")
        if r <= 0: text = re.sub(r"\s*\|\s*", " | ", text)
        out.append("#" * min(d, 6) + " " + text); stack.append((r, "h", d)); cnt[name or RANK_NAME[r]] += 1
    def emit_item(r, text):
        while stack and stack[-1][0] >= r: stack.pop()
        d = sum(1 for e in stack if e[1] == "l")
        out.append("  " * d + "- " + text); stack.append((r, "l", d)); cnt[RANK_NAME[r]] += 1
    def emit_plain(text):
        d = next((e[2] for e in reversed(stack) if e[1] == "l"), None)
        out.append(("  " * (d + 1) if d is not None else "") + text); cnt["普通段落"] += 1
    def split_circ(text, pno, at_start):
        """把段内 ①②③… 拆成平行分点。返回 [(引导语, [分点…]), …]，编号重新从①开始时另起一组。
        圆圈数字只在以下情况算分点：位于段首，或紧跟在 ：；。，等之后，且编号接得上；
        “以上②～④为必要条件，①为参考指标”这类引用不拆。"""
        BOUND = "：:；;。，,）)"
        marks = []                                   # (位置, 编号)
        last = 0
        for m in re.finditer(f"[{CIRC}]", text):
            p, n = m.start(), CIRC.index(m.group()) + 1
            raw = text[p - 1] if p > 0 else ""
            before = text[:p].rstrip()[-1:] if text[:p].strip() else ""
            after = text[p + 1:p + 2]
            if after and after in "～~-—、" or before and before in "～~-—":   # 范围/并列引用：②～④、①②
                continue
            ok_pos = p == 0 or raw in " *" or (before and before in BOUND)
            if not ok_pos: continue
            if n == last + 1 or (last == 0 and p == 0 and at_start):
                marks.append((p, n)); last = n
            elif n == 1 and before in "：:。":         # 新的一组
                marks.append((p, n)); last = 1
            else:
                log.add("待核·圆圈编号未拆分", f"p{pno} {m.group()} 不接续（上一个为 {CIRC[last-1] if last else '无'}）：…{text[max(0,p-15):p+10]}…")
        if not marks: return [(text, [])]
        groups, cur_lead, cur = [], text[:marks[0][0]].strip(), []
        for i, (p, n) in enumerate(marks):
            seg = text[p:(marks[i + 1][0] if i + 1 < len(marks) else len(text))].strip()
            if n == 1 and cur:                       # 编号重新开始：上一组最后一条在“。”之后的部分是下一组的引导语
                prev = cur[-1]; k = prev.rfind("。", 0, len(prev) - 1)
                nxt_lead = ""
                if k != -1: cur[-1], nxt_lead = prev[:k + 1], prev[k + 1:].strip()
                groups.append((cur_lead, cur)); cur_lead, cur = nxt_lead, []
            cur.append(seg)
        groups.append((cur_lead, cur))
        return groups
    for b in blocks:
        txt = b["text"]
        for a, v in PHRASE.items():
            if a in txt: txt = txt.replace(a, v); log.add("字形·词组修正", f"{a} → {v}")
            if b.get("bold") and a in b["bold"]: b["bold"] = b["bold"].replace(a, v)
        if b["kind"] == "h": emit_head(b["rank"], txt, b["name"]); continue
        if b["rank"] == 4 and b["bold"] and txt.startswith(b["bold"]):
            body_ = txt[len(b["bold"]):].strip()
            first = f"**{b['bold'].strip()}**" + (" " + body_ if body_ else "")
        else:
            first = txt
        groups = split_circ(first, b["pno"], b["rank"] == 7)
        for gi, (lead, items) in enumerate(groups):
            if lead:
                if gi == 0 and b["rank"] is not None and b["rank"] != 7: emit_item(b["rank"], lead)
                else:
                    while stack and stack[-1][0] == 7: stack.pop()
                    emit_plain(lead)
            for it in items: emit_item(7, it)
        while stack and stack[-1][0] == 7: stack.pop()   # ①② 只挂在本段下面，不影响后面的段落
    md = "\n\n".join(out) + "\n"
    # 组合附加符号兜底：文本模式里还在的，按前后各 2 字的上下文插回
    def mp(s): return "".join(GLYPH.get(ord(c), c) for c in s)
    fixes = set()
    for page in doc:
        tx = re.sub(r"\s+", "", page.get_text("text"))
        for k, ch in enumerate(tx):
            if unicodedata.category(ch) == "Mn" and ord(ch) in GLYPH and k >= 2:
                fixes.add((mp(tx[k - 2:k]), GLYPH[ord(ch)], mp(tx[k + 1:k + 3])))
    for a, ch, b_ in fixes:
        ws = r"[\s#*]*"
        pat = "(" + ws.join(map(re.escape, a)) + ")(" + ws + ws.join(map(re.escape, b_)) + ")"
        md, n = re.subn(pat, lambda m: m.group(1) + ch + m.group(2), md)
        if n: log.add("字形·组合符号补字", f"{a}【{ch}】{b_} ×{n}")
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(md, encoding="utf-8")
    if json_path:
        data = md_to_json(md, log)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        cnt["JSON疾病"] = len(data)
    left_fffd = md.count("�")
    order = ["待核·未找到章标题", "待核·本章无节标题", "待核·未找到节标题","待核·缩进不明确", "待核·圆圈编号未拆分",
             "未识别字形", "字形·按规则推断", "字形·词组修正", "字形·组合符号补字", "上下标", "标题折行合并", "段落跨页续接",
             "删除·表格", "删除·图注", "删除·小字（图例/表注等）", "删除·图内文字", "删除·作者署名", "删除·标记",
             "删除·章标题", "删除·页眉页脚", "删除·不属于本章", "删除·不属于本节"]
    rec = [f"# {pdf_path.stem} 识别记录\n", "分级统计：" + "，".join(f"{k}×{v}" for k, v in cnt.items()),
           f"\n残留缺字 �：{left_fffd}"]
    for key in order + [k for k in log.d if k not in order]:
        v = log.d.get(key)
        if v: rec.append(f"\n## {key}（{len(v)}）\n"); rec += [f"- {x}" for x in v]
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("\n".join(rec) + "\n", encoding="utf-8")
    return cnt, left_fffd, {k: len(v) for k, v in log.d.items() if k.startswith("待核")}

def report(name, cnt, f, todo):
    print(f"✓ {name:40s} " + " ".join(f"{k}×{v}" for k, v in cnt.items())
          + (f" | 缺字{f}" if f else "") + ("".join(f" | {k[3:]}{v}" for k, v in todo.items())))

def main():
    args = sys.argv[1:]
    force = "-f" in args
    whole = "-w" in args
    to_json = "-json" in args
    args = [a for a in args if a not in ("-f", "-w", "-json")]
    if not args:
        sys.exit("用法:\n  pdf2md [-f] [-w] [-json] a.pdf [b.pdf ...]   在 PDF 同目录生成同名 .md（已存在则跳过，-f 覆盖）\n"
                 "  pdf2md [-w] [-json] <源目录> <输出目录>       整个目录批量转换到新目录\n"
                 "  -w  输入为整章：保留章标题及全部各节（章-节-知识点）；不加则只取第一节\n"
                 "  -json  另存同名 .json：每种疾病（【】的上一级标题）一个字段")
    if all(a.lower().endswith(".pdf") for a in args):
        for a in args:
            pdf = pathlib.Path(a).expanduser().resolve()
            if not pdf.is_file(): print(f"✗ 找不到文件: {pdf}"); continue
            md = pdf.with_suffix(".md"); js = pdf.with_suffix(".json") if to_json else None
            exist = [p for p in (md, js) if p and p.exists()]
            if exist and not force:
                print(f"⚠ 已存在，跳过（加 -f 覆盖）: " + "、".join(map(str, exist))); continue
            report(pdf.name, *convert(pdf, md, pdf.parent / "_识别记录" / f"{pdf.stem}_识别记录.md", whole, js))
    elif len(args) == 2 and pathlib.Path(args[0]).expanduser().is_dir():
        src, dst = pathlib.Path(args[0]).expanduser(), pathlib.Path(args[1]).expanduser()
        for pdf in sorted(src.rglob("*.pdf")):
            rel = pdf.relative_to(src).with_suffix(".md")
            report(str(rel), *convert(pdf, dst / rel, dst / "_识别记录" / f"{pdf.stem}_识别记录.md", whole,
                                      dst / rel.with_suffix(".json") if to_json else None))
    else:
        sys.exit("参数不对：要么全是 .pdf 文件，要么是 <源目录> <输出目录>")


if __name__ == "__main__":
    main()
