"""Refaz em MIDI as músicas antigas do catálogo, que não têm o corte original no PC.

O corte do jogo não está no PC, então o início do trecho é achado pela letra: cada linha do catálogo
(`tempo` contado do início do corte) é procurada na letra sincronizada do lrclib (tempo contado do
início da música). A diferença que mais se repete é o início do corte.

Para cada id:
  1. baixa o original do YouTube (SoundCloud se o YouTube bloquear), se ainda não estiver no PC;
  2. acha o início pelo lrclib;
  3. roda o midi_v2.py com a duração do catálogo + 5 s de folga;
  4. grava o resultado no registro (dá para parar e retomar).

Uso (de dentro de kbr_system):
  python -u legado.py --catalogo ../src/ReplicatedStorage/Utils/MusicCatalog.luau \
      --registro ../musicas/lote/legado.json id1 id2 ...
"""
from __future__ import annotations

import argparse
import difflib
import json
import pathlib
import re
import subprocess
import sys
import time

import librosa

from downloader import download_mp3
from lote_curadoria import AQUI, PY, Bloqueado, achar_soundcloud, achar_video, log, norm
from lyric_fetcher import parse_lrc_content, search_lrclib
from midi_v2 import estilo_do_genero

SAIDA_KBR = AQUI / "music" / "generated_output"
SAIDA_MIDI = AQUI / "music" / "midi_v2"
FOLGA = 5.0
ESPERA_ENTRE_DOWNLOADS = 60


def entrada_do_catalogo(fonte: str, id_: str) -> dict:
    i = fonte.index(f'["{id_}"]')
    bloco = fonte[i: fonte.index("IconId", i)]
    campo = lambda k: re.search(rf'{k}\s*=\s*"([^"]*)"', bloco).group(1)
    letras = [(float(t), x) for t, x in re.findall(r'tempo\s*=\s*([\d.]+),\s*texto\s*=\s*"([^"]*)"', bloco)
              if re.search(r"\w", x)]  # sem as linhas vazias e "..."
    return {"titulo": campo("Title"), "artista": campo("Artist"), "genero": campo("Genre"),
            "duracao": float(re.search(r"Duration\s*=\s*([\d.]+)", bloco).group(1)), "letras": letras}


def baixar(m: dict, destino: pathlib.Path) -> str:
    try:
        url = achar_video(m["titulo"], m["artista"])
        try:
            download_mp3(url, destino)
        except Exception as e:  # noqa: BLE001
            if "not a bot" in str(e).lower() or "sign in to confirm" in str(e).lower():
                raise Bloqueado(str(e)) from e
            raise
        time.sleep(ESPERA_ENTRE_DOWNLOADS)
        return url
    except Bloqueado:
        url = achar_soundcloud(m["titulo"], m["artista"])
        download_mp3(url, destino)
        return url


def achar_inicio(m: dict, duracao_audio: float) -> tuple[float, int, int]:
    """(início em s, linhas que concordam, linhas do catálogo)"""
    cands = [c for c in search_lrclib(m["titulo"], m["artista"]) if c.get("syncedLyrics")]
    if not cands:
        raise RuntimeError("sem letra sincronizada no lrclib")
    cands.sort(key=lambda c: abs((c.get("duration") or 0) - duracao_audio))
    melhor = None
    for c in cands[:5]:
        lrc = [(e["time"], norm(e["text"])) for e in parse_lrc_content(c["syncedLyrics"]) if e["text"].strip()]
        difs = []
        for t, txt in m["letras"]:
            n = norm(txt)
            for tl, xl in lrc:
                if difflib.SequenceMatcher(None, n, xl).ratio() >= 0.8:
                    difs.append(tl - t)
        if not difs:
            continue
        # a diferença com mais vizinhas a até 0,6 s
        votos = max(((d, [x for x in difs if abs(x - d) <= 0.6]) for d in difs), key=lambda v: len(v[1]))
        ok = len(votos[1])
        inicio = sorted(votos[1])[len(votos[1]) // 2]
        if melhor is None or ok > melhor[1]:
            melhor = (round(inicio, 2), ok, len(m["letras"]))
    if melhor is None:
        raise RuntimeError("nenhuma linha do catálogo bate com o lrclib")
    return melhor


def refinar_pela_voz(id_: str, original: pathlib.Path, m: dict, estimado: float, margem: float = 3.5) -> float:
    """Ajusta o início (±margem) para as linhas do catálogo caírem onde a voz começa a cantar."""
    import numpy as np
    from midi_v2 import cortar, separar
    pasta = SAIDA_MIDI / id_ / "_janela"
    pasta.mkdir(parents=True, exist_ok=True)
    w0 = max(0.0, estimado - margem - 1)
    janela = pasta / "janela.wav"
    if not janela.exists():
        cortar(original, w0, m["duracao"] + 2 * margem + 2, janela)
    voz = separar(janela, pasta)["vocals"]
    y, sr = librosa.load(str(voz), sr=22050)
    env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=256)
    env = env / (env.max() + 1e-9)
    tt = librosa.frames_to_time(np.arange(len(env)), sr=sr, hop_length=256)
    linhas = np.array([t for t, _ in m["letras"]])

    def nota(inicio: float) -> float:
        tot = 0.0
        for a in linhas + inicio - w0:
            sel = (tt >= a - 0.1) & (tt < a + 0.35)
            tot += env[sel].max() if sel.any() else 0.0
        return tot

    cands = np.arange(estimado - margem, estimado + margem, 0.02)
    notas = np.array([nota(c) for c in cands])
    return round(float(cands[int(np.argmax(notas - 0.02 * np.abs(cands - estimado)))]), 2)


def processar(id_: str, m: dict) -> dict:
    reg = {"id": id_, "titulo": m["titulo"], "artista": m["artista"], "genero": m["genero"],
           "status": "falhou", "motivo": "", "acordes": None, "golpes": None, "assetId": None, "fonte": None,
           "inicio": None, "linhas_ok": None}
    original = SAIDA_KBR / f"{id_}_original.mp3"
    if not original.exists():
        reg["fonte"] = baixar(m, original)
    dur_audio = librosa.get_duration(path=str(original))
    inicio, ok, total = achar_inicio(m, dur_audio)
    reg["inicio"], reg["linhas_ok"] = inicio, f"{ok}/{total}"
    if ok < max(3, total // 2) or inicio < 0:
        reg["motivo"] = f"início incerto pelo lrclib ({ok}/{total} linhas batem, início {inicio:.1f} s)"
        return reg
    inicio = refinar_pela_voz(id_, original, m, inicio)
    reg["inicio"] = inicio
    duracao = min(m["duracao"] + FOLGA, dur_audio - inicio)
    cmd = [PY, "-u", "midi_v2.py", "--entrada", str(original), "--inicio", str(inicio), "--duracao", str(round(duracao, 2)),
           "--id", id_, "--estilo", estilo_do_genero(m["genero"])]
    r = subprocess.run(cmd, cwd=AQUI, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        reg["motivo"] = "midi_v2 falhou: " + (r.stderr or r.stdout).strip().splitlines()[-1][:160]
        return reg
    rel = json.loads((SAIDA_MIDI / id_ / "relatorio.json").read_text(encoding="utf-8"))
    rel["folga"] = FOLGA
    (SAIDA_MIDI / id_ / "relatorio.json").write_text(json.dumps(rel, ensure_ascii=False, indent=1), encoding="utf-8")
    med = rel["medidas"]
    reg["acordes"], reg["golpes"] = med["acordes_iguais"], med["golpes_no_tempo"]
    golpes = int(med["golpes_no_tempo"].rstrip("%"))
    if med["acordes_iguais"] >= 0.84 and golpes >= 80:
        reg["status"] = "pronta"
    else:
        reg["status"], reg["motivo"] = "ouvir", "abaixo do controle (acordes ≥ 0,84 e golpes ≥ 80%)"
    return reg


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--catalogo", type=pathlib.Path, required=True)
    ap.add_argument("--registro", type=pathlib.Path, required=True)
    ap.add_argument("ids", nargs="+")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    fonte = a.catalogo.read_text(encoding="utf-8")
    registro = json.loads(a.registro.read_text(encoding="utf-8")) if a.registro.exists() else []
    feitos = {r["id"] for r in registro}
    fila = [i for i in a.ids if i not in feitos]
    log(f"{len(fila)} músicas na fila")
    for n, id_ in enumerate(fila, 1):
        try:
            reg = processar(id_, entrada_do_catalogo(fonte, id_))
        except Exception as e:  # noqa: BLE001
            reg = {"id": id_, "status": "falhou", "motivo": str(e)[:200]}
        registro.append(reg)
        a.registro.parent.mkdir(parents=True, exist_ok=True)
        a.registro.write_text(json.dumps(registro, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"[{n}/{len(fila)}] {id_}: {reg['status']} {reg.get('golpes') or ''} {reg.get('linhas_ok') or ''} {reg.get('motivo') or ''}")
    log("FIM")


if __name__ == "__main__":
    main()
