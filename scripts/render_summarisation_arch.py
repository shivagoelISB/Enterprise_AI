"""Render the document summarisation architecture as a PNG image using Pillow."""

from PIL import Image, ImageDraw, ImageFont
import os

OUT = os.path.join(os.path.dirname(__file__), "../output/summarisation_architecture.png")
os.makedirs(os.path.dirname(OUT), exist_ok=True)

# ── Fonts ─────────────────────────────────────────────────────────────────────
FONT_DIR  = "/System/Library/Fonts/Supplemental"
FONT_BASE = "/System/Library/Fonts"

def _font(name, size):
    for path in [f"{FONT_DIR}/{name}", f"{FONT_BASE}/{name}"]:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()

F_TITLE  = _font("Arial Bold.ttf",         15)
F_BODY   = _font("Arial.ttf",              12)
F_SMALL  = _font("Arial.ttf",              10)
F_HEAD   = _font("Arial Bold.ttf",         22)
F_BADGE  = _font("Arial Bold.ttf",         11)

# ── Colour palette ────────────────────────────────────────────────────────────
BG        = "#F0F4F8"
DARK      = "#1E293B"
MID       = "#475569"
LIGHT     = "#CBD5E1"

C_INGEST  = "#3B82F6"   # blue   — ingestion
C_DETECT  = "#8B5CF6"   # purple — detection / routing
C_STUFF   = "#10B981"   # green  — stuff strategy
C_REFINE  = "#F59E0B"   # amber  — refine strategy
C_NUMERIC = "#EF4444"   # red    — numeric / excel
C_ARABIC  = "#EC4899"   # pink   — arabic
C_OUTPUT  = "#0EA5E9"   # sky    — output
C_GATE    = "#6B7280"   # grey   — gates

WHITE     = "#FFFFFF"
ARROW     = "#334155"

W, H = 1100, 1580

# ── Canvas ────────────────────────────────────────────────────────────────────
img  = Image.new("RGB", (W, H), BG)
draw = ImageDraw.Draw(img)


# ── Helpers ───────────────────────────────────────────────────────────────────

def box(x, y, w, h, fill, radius=10, outline=None, outline_w=2):
    draw.rounded_rectangle([x, y, x+w, y+h], radius=radius,
                            fill=fill, outline=outline or fill, width=outline_w)

def label(text, x, y, w, font=F_BODY, color=WHITE, align="center"):
    lines = text.split("\n")
    line_h = font.size + 4
    total_h = line_h * len(lines)
    ty = y - total_h // 2
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        tw = bbox[2] - bbox[0]
        if align == "center":
            tx = x + (w - tw) // 2
        elif align == "left":
            tx = x + 12
        else:
            tx = x + w - tw - 12
        draw.text((tx, ty), line, font=font, fill=color)
        ty += line_h

def arrow_v(x, y1, y2, color=ARROW, width=2, head=8):
    draw.line([(x, y1), (x, y2 - head)], fill=color, width=width)
    draw.polygon([(x, y2), (x-5, y2-head), (x+5, y2-head)], fill=color)

def arrow_h(x1, x2, y, color=ARROW, width=2, head=8):
    draw.line([(x1, y), (x2 - head, y)], fill=color, width=width)
    draw.polygon([(x2, y), (x2-head, y-5), (x2-head, y+5)], fill=color)

def arrow_diag(x1, y1, x2, y2, color=ARROW, width=2):
    draw.line([(x1, y1), (x2, y2)], fill=color, width=width)
    # small arrowhead
    import math
    angle = math.atan2(y2 - y1, x2 - x1)
    head = 10
    for da in [0.5, -0.5]:
        ex = x2 - head * math.cos(angle + da)
        ey = y2 - head * math.sin(angle + da)
        draw.line([(x2, y2), (int(ex), int(ey))], fill=color, width=width)

def section_label(text, x, y):
    draw.text((x, y), text, font=F_SMALL, fill=MID)


# ═══════════════════════════════════════════════════════════════════════════════
# Layout — top to bottom
# ═══════════════════════════════════════════════════════════════════════════════

cx = W // 2   # centre x

# ── Title ─────────────────────────────────────────────────────────────────────
draw.text((cx - 260, 22), "Document Summarisation — Architecture", font=F_HEAD, fill=DARK)
draw.line([(60, 56), (W-60, 56)], fill=LIGHT, width=1)

# ── 1. Document Input ─────────────────────────────────────────────────────────
y = 72
bw, bh = 340, 48
box(cx-bw//2, y, bw, bh, fill=C_INGEST, radius=8)
label("Document Ingested  (PDF or Excel)", cx-bw//2, y+bh//2, bw, font=F_TITLE)

arrow_v(cx, y+bh, y+bh+24)

# ── 2. Chunk Extraction ───────────────────────────────────────────────────────
y += bh + 24
bh2 = 100
box(cx-bw//2, y, bw, bh2, fill=WHITE, radius=8, outline=C_INGEST)
label("Chunk Extraction", cx-bw//2, y+18, bw, font=F_TITLE, color=DARK)
label("• pypdf → digital text per page\n• Page < 50 chars? → force OCR\n• CMYK images → RGB conversion\n• pytesseract  lang = ara + eng",
      cx-bw//2, y+62, bw, font=F_SMALL, color=MID)

arrow_v(cx, y+bh2, y+bh2+24)

# ── 3. Content-type detection diamond ────────────────────────────────────────
y += bh2 + 24
dw, dh = 220, 56
dx, dy = cx - dw//2, y
# Diamond
pts = [(cx, dy), (cx+dw//2, dy+dh//2), (cx, dy+dh), (cx-dw//2, dy+dh//2)]
draw.polygon(pts, fill=C_DETECT)
label("Is .xlsx file?", cx-dw//2, dy+dh//2, dw, font=F_TITLE)

# YES branch — right
branch_y = dy + dh//2
branch_x_right = cx + dw//2

# NO branch — down
no_arrow_y = dy + dh

# ── Excel branch (RIGHT) ─────────────────────────────────────────────────────
ex_x = cx + 320
ex_bw = 280

arrow_h(branch_x_right, ex_x, branch_y, color=C_NUMERIC)
draw.text((branch_x_right + 8, branch_y - 18), "YES", font=F_BADGE, fill=C_NUMERIC)

# Profiler box
pb_h = 90
pb_y = branch_y - pb_h // 2
box(ex_x, pb_y, ex_bw, pb_h, fill=WHITE, radius=8, outline=C_NUMERIC)
label("Spreadsheet Profiler\n(openpyxl)", ex_x, pb_y+22, ex_bw, font=F_TITLE, color=DARK)
label("• Sheet names & dimensions\n• Column headers\n• Date range\n• Min / Max / Avg per column",
      ex_x, pb_y+58, ex_bw, font=F_SMALL, color=MID)

# Skip classification badge
sc_y = pb_y + pb_h + 10
box(ex_x, sc_y, ex_bw, 34, fill=C_NUMERIC, radius=6)
label("Skip LLM Classification\ndoc_type = \"spreadsheet\"", ex_x, sc_y+17, ex_bw, font=F_SMALL)

# Numeric profile LLM
np_y = sc_y + 34 + 10
box(ex_x, np_y, ex_bw, 50, fill=WHITE, radius=8, outline=C_NUMERIC)
label("LLM: Numeric Profile Prompt\n→ English summary of dataset", ex_x, np_y+25, ex_bw, font=F_SMALL, color=DARK)

arrow_v(ex_x + ex_bw//2, pb_y + pb_h, sc_y)
arrow_v(ex_x + ex_bw//2, sc_y + 34, np_y)

# ── NO branch continues downward ─────────────────────────────────────────────
arrow_v(cx, no_arrow_y, no_arrow_y + 24)
draw.text((cx + 8, no_arrow_y + 4), "NO", font=F_BADGE, fill=C_DETECT)

# ── 4. Phase 1: Classification ────────────────────────────────────────────────
y = no_arrow_y + 24
bh3 = 70
box(cx-bw//2, y, bw, bh3, fill=WHITE, radius=8, outline=C_DETECT)
label("Phase 1 — Classification  (LLM)", cx-bw//2, y+18, bw, font=F_TITLE, color=DARK)
label("Input: first 6,000 chars\nOutput: doc_type · keywords · entities · sensitivity",
      cx-bw//2, y+46, bw, font=F_SMALL, color=MID)

arrow_v(cx, y+bh3, y+bh3+20)

# ── 5. Text quality gate ──────────────────────────────────────────────────────
y += bh3 + 20
gw, gh = 280, 44
gx = cx - gw // 2
box(gx, y, gw, gh, fill=C_GATE, radius=8)
label("Text Quality Gate\n(alnum ratio < 15% → skip)", gx, y+gh//2, gw, font=F_SMALL)

# skip arrow right
skip_x = gx + gw
skip_y = y + gh // 2
arrow_h(skip_x, skip_x + 120, skip_y, color=C_GATE)
draw.text((skip_x + 10, skip_y - 20), "FAIL", font=F_BADGE, fill=C_GATE)
box(skip_x+120, skip_y-18, 130, 36, fill=C_GATE, radius=6)
label("summary = None\n(garbled OCR)", skip_x+120, skip_y, 130, font=F_SMALL)

arrow_v(cx, y+gh, y+gh+20)

# ── 6. Language detection ─────────────────────────────────────────────────────
y += gh + 20
lh = 44
box(cx-gw//2, y, gw, lh, fill=C_ARABIC, radius=8)
label("Detect Language\n(Arabic ratio ≥ 20% → Arabic prompt)", cx-gw//2, y+lh//2, gw, font=F_SMALL)

arrow_v(cx, y+lh, y+lh+20)

# ── 7. Length routing diamond ─────────────────────────────────────────────────
y += lh + 20
dh2 = 56
pts2 = [(cx, y), (cx+dw//2, y+dh2//2), (cx, y+dh2), (cx-dw//2, y+dh2//2)]
draw.polygon(pts2, fill=C_DETECT)
label("Doc length?", cx-dw//2, y+dh2//2, dw, font=F_TITLE)

mid_branch_y = y + dh2 // 2

# LEFT branch — stuff
stuff_x = 60
stuff_bw = 240
arrow_h(cx - dw//2, stuff_x + stuff_bw, mid_branch_y, color=C_STUFF)
draw.text((stuff_x + stuff_bw + 8, mid_branch_y - 18), "≤ 60k chars", font=F_BADGE, fill=C_STUFF)

sh = 110
sy = mid_branch_y - sh // 2
box(stuff_x, sy, stuff_bw, sh, fill=WHITE, radius=8, outline=C_STUFF)
label("STUFF Strategy", stuff_x, sy+18, stuff_bw, font=F_TITLE, color=DARK)
label("Full document text\nin one LLM call\n\nBest quality\nSingle pass",
      stuff_x, sy+68, stuff_bw, font=F_SMALL, color=MID)

# RIGHT branch — refine
refine_x = cx + dw//2
refine_bw = 260
arrow_h(refine_x, refine_x + 30, mid_branch_y, color=C_REFINE)
draw.text((refine_x + 34, mid_branch_y - 18), "> 60k chars", font=F_BADGE, fill=C_REFINE)

rh = 130
ry = mid_branch_y - rh // 2
box(refine_x + 30, ry, refine_bw, rh, fill=WHITE, radius=8, outline=C_REFINE)
label("REFINE Strategy", refine_x+30, ry+18, refine_bw, font=F_TITLE, color=DARK)
label("1. Summarise section 1\n2. For each next section:\n   running summary + section\n   → updated summary\n3. Max 10 iterations\nContext accumulates",
      refine_x+30, ry+76, refine_bw, font=F_SMALL, color=MID)

# ── 8. Output ─────────────────────────────────────────────────────────────────
out_y = y + dh2 + 60
arrow_v(cx, y + dh2, out_y)

# Converge stuff and refine arrows to output
# stuff: from centre of stuff box down to out_y
stuff_cx = stuff_x + stuff_bw // 2
draw.line([(stuff_cx, sy + sh), (stuff_cx, out_y)], fill=C_STUFF, width=2)
draw.line([(stuff_cx, out_y), (cx, out_y)], fill=C_STUFF, width=2)

refine_cx = refine_x + 30 + refine_bw // 2
draw.line([(refine_cx, ry + rh), (refine_cx, out_y)], fill=C_REFINE, width=2)
draw.line([(refine_cx, out_y), (cx, out_y)], fill=C_REFINE, width=2)

# Excel path converge
excel_cx = ex_x + ex_bw // 2
excel_bottom = np_y + 50
draw.line([(excel_cx, excel_bottom), (excel_cx, out_y)], fill=C_NUMERIC, width=2)
draw.line([(excel_cx, out_y), (cx, out_y)], fill=C_NUMERIC, width=2)

ow, oh = 400, 60
ox = cx - ow // 2
box(ox, out_y, ow, oh, fill=C_OUTPUT, radius=8)
label("brief_summary  →  Postgres documents table\nVisible in E-Library UI  ·  /api/documents/",
      ox, out_y + oh // 2, ow, font=F_BODY)

# ── Model badge ───────────────────────────────────────────────────────────────
mb_y = out_y + oh + 24
box(cx - 200, mb_y, 400, 38, fill=DARK, radius=8)
label("Model: qwen2.5:3b via Ollama (on-premise · no external API)",
      cx-200, mb_y+19, 400, font=F_SMALL)

# ── Legend ────────────────────────────────────────────────────────────────────
leg_y = mb_y + 56
draw.text((60, leg_y), "Legend", font=F_BADGE, fill=DARK)
leg_y += 20
items = [
    (C_INGEST,  "Ingestion / Extraction"),
    (C_DETECT,  "Detection / Routing"),
    (C_STUFF,   "Stuff Strategy (short docs)"),
    (C_REFINE,  "Refine Strategy (long docs)"),
    (C_NUMERIC, "Numeric / Excel path"),
    (C_ARABIC,  "Arabic language detection"),
    (C_OUTPUT,  "Output / Storage"),
    (C_GATE,    "Quality Gate"),
]
lx = 60
for color, text in items:
    draw.rounded_rectangle([lx, leg_y+2, lx+20, leg_y+16], radius=3, fill=color)
    draw.text((lx+28, leg_y), text, font=F_SMALL, fill=DARK)
    lx += 200 if lx < 500 else -lx + 60
    if lx == 60:
        leg_y += 22

# ── Save ─────────────────────────────────────────────────────────────────────
img.save(OUT, dpi=(150, 150))
print(f"Saved → {OUT}")
