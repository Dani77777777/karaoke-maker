"""Transformar palavras com tempos em linhas de karaoke, e aplicar correções do utilizador."""

from __future__ import annotations

import difflib

MAX_CHARS = 42        # tamanho máximo de uma linha no ecrã (as maiores encolhem para caber)
GAP_SPLIT = 1.0       # uma pausa maior do que isto (s) começa uma linha nova
MIN_WORD = 0.06       # duração mínima de uma palavra (s)
PUNCTUATION = ",;:.!?…"


def _clean(words: list[dict]) -> list[dict]:
    """Garante tempos crescentes e durações mínimas."""
    out, last_start = [], 0.0
    for w in words:
        start = max(float(w["start"]), last_start)
        end = max(float(w["end"]), start + MIN_WORD)
        out.append({"text": str(w["text"]).strip(), "start": round(start, 3), "end": round(end, 3)})
        last_start = start + 0.01
    return [w for w in out if w["text"]]


def _length(words: list[dict]) -> int:
    return sum(len(w["text"]) for w in words) + max(len(words) - 1, 0)


def make_line(words: list[dict]) -> dict:
    return {
        "start": words[0]["start"],
        "end": words[-1]["end"],
        "text": " ".join(w["text"] for w in words),
        "words": words,
    }


def _split_long(words: list[dict]) -> list[list[dict]]:
    """Parte uma linha comprida no melhor sítio: perto do meio, de preferência numa pausa ou pontuação."""
    if len(words) < 2 or _length(words) <= MAX_CHARS:
        return [words]
    total = _length(words)
    best, best_score, acc = 1, None, 0
    for i in range(1, len(words)):
        acc += len(words[i - 1]["text"]) + 1
        balance = abs(acc - total / 2) / total
        gap = max(0.0, words[i]["start"] - words[i - 1]["end"])
        punct = words[i - 1]["text"][-1] in PUNCTUATION
        score = balance - min(gap, 1.0) * 0.3 - (0.2 if punct else 0.0)
        if best_score is None or score < best_score:
            best, best_score = i, score
    return _split_long(words[:best]) + _split_long(words[best:])


def build_lines(segments: list[dict]) -> list[dict]:
    """Segmentos do Whisper -> linhas de karaoke."""
    groups: list[list[dict]] = []
    for seg in segments:
        words = _clean(seg.get("words", []))
        current: list[dict] = []
        for w in words:
            if current and w["start"] - current[-1]["end"] > GAP_SPLIT:
                groups += _split_long(current)
                current = []
            current.append(w)
        if current:
            groups += _split_long(current)

    # Junta linhas muito curtas ("Oh", "Yeah") à seguinte quando vêm logo a seguir.
    merged: list[list[dict]] = []
    for group in groups:
        if merged:
            prev = merged[-1]
            short = _length(prev) <= 10 or _length(group) <= 6
            close = group[0]["start"] - prev[-1]["end"] < 0.6
            if short and close and _length(prev) + 1 + _length(group) <= MAX_CHARS:
                merged[-1] = prev + group
                continue
        merged.append(group)

    # Tempos sempre crescentes entre linhas.
    all_words = _clean([w for g in merged for w in g])
    lines, i = [], 0
    for group in merged:
        n = len(group)
        lines.append(make_line(all_words[i:i + n]))
        i += n
    return [line for line in lines if line["words"]]


# ------------------------------------------------------------------- correções

def _spread(tokens: list[str], start: float, end: float) -> list[dict]:
    """Distribui palavras por um intervalo, em proporção ao tamanho de cada uma."""
    end = max(end, start + MIN_WORD * len(tokens))
    weights = [len(t) + 1 for t in tokens]
    total = float(sum(weights))
    out, t = [], start
    for token, weight in zip(tokens, weights):
        dur = (end - start) * weight / total
        out.append({"text": token, "start": round(t, 3), "end": round(t + dur * 0.95, 3)})
        t += dur
    return out


def _retime(old: list[dict], tokens: list[str], line_start: float, line_end: float) -> list[dict]:
    """Mantém os tempos das palavras que não mudaram e reparte o tempo pelas que mudaram."""
    sm = difflib.SequenceMatcher(
        a=[w["text"].lower() for w in old], b=[t.lower() for t in tokens], autojunk=False
    )
    out: list[dict] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            out += [{**old[i1 + k], "text": tokens[j1 + k]} for k in range(i2 - i1)]
        elif tag in ("replace", "insert"):
            if i2 > i1:  # as palavras novas ocupam o tempo das que substituem
                span_start, span_end = old[i1]["start"], old[i2 - 1]["end"]
            else:        # palavras acrescentadas: usam a pausa entre vizinhas
                span_start = old[i1 - 1]["end"] if i1 > 0 else line_start
                span_end = old[i1]["start"] if i1 < len(old) else line_end
                if span_end - span_start < 0.15 * (j2 - j1) and i1 > 0:
                    span_start = (old[i1 - 1]["start"] + old[i1 - 1]["end"]) / 2
            out += _spread(tokens[j1:j2], span_start, span_end)
        # "delete": as palavras apagadas simplesmente desaparecem
    return _clean(out)


def apply_edits(lines: list[dict], texts: list[str]) -> list[dict]:
    """Aplica o texto corrigido (uma entrada por linha). Linha vazia = apagar a linha."""
    if len(texts) != len(lines):
        raise ValueError("O número de linhas não corresponde à letra atual.")
    out = []
    for line, text in zip(lines, texts):
        tokens = (text or "").split()
        if not tokens:
            continue
        words = _retime(line["words"], tokens, line["start"], line["end"])
        if words:
            out.append(make_line(words))
    return out
