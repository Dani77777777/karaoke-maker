"""Gerar as legendas de karaoke em ASS (desenhadas pelo libass dentro do ffmpeg).

Estilo clássico de karaoke:
- duas filas que alternam: enquanto uma linha é cantada, a seguinte já está à vista;
- cada palavra enche de branco para dourado ao ritmo do canto (\\kf);
- contagem (● ● ●) antes de a voz entrar depois de uma pausa;
- ecrã de título na introdução e ♪ nas partes só instrumentais.
"""

from __future__ import annotations

from pathlib import Path

from . import config

W, H = config.VIDEO_WIDTH, config.VIDEO_HEIGHT
CX = W // 2
ROWS = (round(H * 0.47), round(H * 0.61))   # y das duas filas de letra
LEAD = 3.0          # quanto tempo antes de ser cantada a linha aparece (s)
TAIL = 0.6          # quanto tempo fica depois da última palavra (s)
NEW_VERSE_GAP = 4.5 # pausa (s) a partir da qual se recomeça na fila de cima, com contagem
BREAK_GAP = 4.0     # ecrã vazio durante mais do que isto mostra ♪
FONT = "Arial"
LYRIC_SIZE = 80
MAX_TEXT_WIDTH = W - 200

# Cores em RRGGBB.
GOLD = "FFC93C"
WHITE = "FFFFFF"
INK = "1A0B2E"
SOFT = "C9C3E6"


def ass_color(rgb: str, alpha: int = 0) -> str:
    """'RRGGBB' -> '&HAABBGGRR' (o ASS guarda as cores ao contrário, com transparência)."""
    r, g, b = rgb[0:2], rgb[2:4], rgb[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def ts(t: float) -> str:
    cs = max(0, int(round(t * 100)))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def esc(text: str) -> str:
    return text.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")


_NARROW = set("iIl.,;:!|'`’ftj()[]")
_WIDE = set("mwMW@")


def text_width(text: str, size: int) -> float:
    """Largura aproximada em Arial Bold, para encolher linhas que não cabem."""
    units = 0.0
    for ch in text:
        if ch == " ":
            units += 0.28
        elif ch in _NARROW:
            units += 0.31
        elif ch in _WIDE:
            units += 0.88
        elif ch.isupper():
            units += 0.70
        else:
            units += 0.57
    return units * size


def _style(name, size, primary, secondary, outline, back, outline_w=5, shadow=3, bold=True):
    return (
        f"Style: {name},{FONT},{size},{primary},{secondary},{outline},{back},"
        f"{-1 if bold else 0},0,0,0,100,100,0,0,1,{outline_w},{shadow},5,60,60,0,1"
    )


STYLES = "\n".join([
    # PrimaryColour = já cantado; SecondaryColour = por cantar (o \kf passa de um para o outro).
    _style("Lyric", LYRIC_SIZE, ass_color(GOLD), ass_color(WHITE), ass_color(INK), ass_color("000000", 0x70)),
    _style("Title", 104, ass_color(WHITE), ass_color(WHITE), ass_color(INK), ass_color("000000", 0x70), 6, 4),
    _style("Artist", 58, ass_color(SOFT), ass_color(SOFT), ass_color(INK), ass_color("000000", 0x80), 4, 2, False),
    _style("Cue", 64, ass_color(GOLD), ass_color(GOLD), ass_color(INK), ass_color("000000", 0x80), 4, 2),
    _style("Corner", 34, ass_color(SOFT, 0x50), ass_color(SOFT, 0x50), ass_color(INK, 0x60), ass_color("000000", 0xFF), 2, 0, False),
])

HEADER = """[Script Info]
; Gerado pelo Karaoke Maker
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{styles}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _event(start: float, end: float, style: str, text: str, layer: int = 1) -> str:
    return f"Dialogue: {layer},{ts(start)},{ts(end)},{style},,0,0,0,,{text}"


def _karaoke_text(line: dict, shown_at: float) -> str:
    """Texto com as marcas \\k/\\kf, em centésimos de segundo a contar de quando a linha aparece."""
    def cs(t: float) -> int:
        return int(round((t - shown_at) * 100))

    words = line["words"]
    parts = [f"{{\\k{max(cs(words[0]['start']), 0)}}}"]  # espera, ainda branca
    for j, w in enumerate(words):
        start = cs(w["start"])
        text = esc(w["text"])
        if j + 1 < len(words):
            nxt = cs(words[j + 1]["start"])
            end = cs(w["end"])
            if nxt - end > 40:  # pausa a meio da linha: a palavra acaba de encher e espera
                fill = max(end - start, 1)
                parts.append(f"{{\\kf{fill}}}{text} ")
                parts.append(f"{{\\k{max(nxt - start - fill, 0)}}}")
            else:
                parts.append(f"{{\\kf{max(nxt - start, 1)}}}{text} ")
        else:
            parts.append(f"{{\\kf{max(cs(w['end']) - start, 1)}}}{text}")
    return "".join(parts)


def _layout(lines: list[dict]) -> list[dict]:
    """Decide a fila e o intervalo em que cada linha está no ecrã."""
    placed: list[dict] = []
    last_on_row: list[dict | None] = [None, None]
    prev_end = None
    for i, line in enumerate(lines):
        gap = line["start"] - (prev_end if prev_end is not None else 0.0)
        new_verse = i == 0 or gap >= NEW_VERSE_GAP
        row = 0 if new_verse else 1 - placed[-1]["row"]
        prev_same = last_on_row[row]
        shown = line["start"] - LEAD
        if prev_same is not None:
            shown = max(shown, prev_same["line"]["end"] + 0.15)
        shown = max(min(shown, line["start"] - 0.35), 0.0)
        item = {"line": line, "row": row, "shown": shown, "hidden": line["end"] + TAIL,
                "countdown": new_verse and line["start"] >= 3.0}
        placed.append(item)
        last_on_row[row] = item
        prev_end = line["end"]

    # A linha sai antes de a próxima da mesma fila entrar (nunca se sobrepõem).
    for i, item in enumerate(placed):
        for later in placed[i + 1:]:
            if later["row"] == item["row"]:
                item["hidden"] = min(item["hidden"], later["shown"] - 0.05)
                break
        item["hidden"] = max(item["hidden"], item["shown"] + 0.2)
    return placed


def build_ass(lines: list[dict], title: str, artist: str | None, duration: float) -> str:
    events: list[str] = []
    placed = _layout(lines)
    first_shown = placed[0]["shown"] if placed else duration

    # Ecrã de título durante a introdução.
    if not placed:
        events.append(_event(0.2, max(duration - 0.2, 0.5), "Title",
                             f"{{\\an5\\pos({CX},{round(H * 0.44)})\\fad(500,500)}}{esc(title)}"))
        events.append(_event(0.2, max(duration - 0.2, 0.5), "Artist",
                             f"{{\\an5\\pos({CX},{round(H * 0.56)})\\fad(500,500)}}Não foi detetada letra nesta música"))
    elif first_shown >= 2.0:
        end = first_shown - 0.25
        events.append(_event(0.15, end, "Title",
                             f"{{\\an5\\pos({CX},{round(H * 0.44)})\\fad(500,350)}}{esc(title)}"))
        if artist:
            events.append(_event(0.4, end, "Artist",
                                 f"{{\\an5\\pos({CX},{round(H * 0.54)})\\fad(500,350)}}{esc(artist)}"))

    # Título discreto no canto durante a música.
    if placed:
        corner = esc(title + (f" — {artist}" if artist else ""))
        events.append(_event(first_shown, duration, "Corner", f"{{\\an7\\pos(56,44)\\fad(600,600)}}{corner}", 0))

    for item in placed:
        line, y = item["line"], ROWS[item["row"]]
        width = text_width(line["text"], LYRIC_SIZE)
        scale = "" if width <= MAX_TEXT_WIDTH else f"\\fscx{int(MAX_TEXT_WIDTH / width * 100)}\\fscy{int(MAX_TEXT_WIDTH / width * 100)}"
        tags = f"{{\\an5\\pos({CX},{y})\\fad(180,220){scale}}}"
        events.append(_event(item["shown"], item["hidden"], "Lyric", tags + _karaoke_text(line, item["shown"])))

        if item["countdown"]:
            start = line["start"]
            cue_y = ROWS[0] - 105
            for k, dots in enumerate(("● ● ●", "● ●", "●")):
                a, b = start - 3 + k, start - 2 + k - (0.05 if k == 2 else 0)
                if a >= 0:
                    events.append(_event(a, b, "Cue", f"{{\\an5\\pos({CX},{cue_y})}}{dots}"))

    # ♪ quando o ecrã fica muito tempo sem letra (pausas instrumentais e final).
    intervals = sorted((p["shown"], p["hidden"]) for p in placed)
    merged: list[list[float]] = []
    for a, b in intervals:
        if merged and a <= merged[-1][1] + 0.05:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    gaps = [(merged[k][1], merged[k + 1][0]) for k in range(len(merged) - 1)]
    if merged:
        gaps.append((merged[-1][1], duration))
    for a, b in gaps:
        limit = BREAK_GAP if b < duration else 3.0
        if b - a >= limit:
            events.append(_event(a + 0.5, b - 0.3, "Cue",
                                 f"{{\\an5\\pos({CX},{round(H * 0.52)})\\fad(600,400)}}♪"))

    return HEADER.format(w=W, h=H, styles=STYLES) + "\n".join(events) + "\n"


def write_ass(path: Path, lines: list[dict], title: str, artist: str | None, duration: float) -> None:
    # utf-8 com BOM: o libass identifica a codificação sem ambiguidade (acentos, ♪, ●).
    Path(path).write_text(build_ass(lines, title, artist, duration), encoding="utf-8-sig")
