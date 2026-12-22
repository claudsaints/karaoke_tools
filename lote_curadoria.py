"""Processa uma curadoria inteira sem IA: baixa, corta, faz o MIDI e mede.

Feito para rodar sozinho num terminal (sem gastar tokens). Para cada música pendente:
  1. acha o vídeo oficial no YouTube (sem karaokê/cover) e baixa com o kbr_tool.py
     (letra do lrclib, corte do refrão da curadoria, 5 s de folga);
  2. aplica as trocas de palavras da curadoria no .lua;
  3. roda o midi_v2.py (versão A) e lê o relatorio.json;
  4. grava o status em um registro JSON, música a música (dá para parar e retomar).

Status: "pronta" (passou no controle, falta revisar o trecho e subir), "ouvir" (abaixo do
controle ou gênero que o jogo não tem), "falhou" (com motivo). Upload e MusicCatalog ficam
para depois, numa sessão curta com o Claude.

Uso (dentro de kbr_system, com o Python do kbr_env):
  python lote_curadoria.py --curadoria ../musicas/curadoria/2026-12.json \
      --registro ../musicas/lote/script.json --pular ../musicas/lote/A.json ../musicas/lote/B.json
  Em paralelo (um registro por terminal): --parte 1/2 --registro ../musicas/lote/script_p1.json --pular ... script.json
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys
import time
import unicodedata

import yt_dlp

AQUI = pathlib.Path(__file__).resolve().parent
SAIDA_KBR = AQUI / "music" / "generated_output"
SAIDA_MIDI = AQUI / "music" / "midi_v2"
PY = sys.executable

GENEROS_DO_JOGO = {"ROCK", "MPB", "MPB/BOSSA", "MPB/REGGAE", "SERTANEJO", "RAP/TRAP/FUNK", "POP", "SAMBA", "FORRO", "FORRO/PISEIRO", "GOSPEL"}
FEITOS = {"eu_te_seguro_01", "tubaroes_01", "ignora_01", "cadeira_cativa_01", "peao_todo_tatuado_01", "morena_01",
          "p_do_pecado_01", "jetski_01", "ah_jesus_01", "posso_ate_nao_te_dar_flores_01"}
RUIM_NO_TITULO = re.compile(r"karaok|cover|playback|instrumental|lyric|letra|8d|slowed|speed|remix|reaç|reac|tutorial|aula|cifra|par[oó]dia|bootleg|mashup|vers[aã]o funk|vers[aã]o pagode|bregadeira|ac[uú]stico|amplugad|medley|\bvs\b|\bdj\b", re.I)
PALAVROES = ["porra", "caralho", "foda", "puta", "merda", "buceta", "cu ", "piroca", "pau no", "viado", "cacete", "arrombad"]
ESPERA_ENTRE_DOWNLOADS = 60
ESPERA_BLOQUEIO = 600


def norm(s: str) -> str:
    return unicodedata.normalize("NFKD", s.lower()).encode("ascii", "ignore").decode()


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


class Bloqueado(Exception):
    pass


def achar_video(titulo: str, artista: str) -> str:
    """Primeiro resultado que parece o áudio/clipe oficial (sem karaokê/cover), de 1:30 a 7 min."""
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist"}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            res = ydl.extract_info(f"ytsearch8:{artista} {titulo} clipe oficial", download=False)
    except Exception as e:  # noqa: BLE001
        if "bot" in str(e).lower() or "sign in" in str(e).lower():
            raise Bloqueado(str(e)) from e
        raise
    cands = [e for e in res.get("entries", []) if e and 90 <= (e.get("duration") or 0) <= 420
             and not RUIM_NO_TITULO.search(e.get("title", ""))]
    if not cands:
        raise RuntimeError("nenhum vídeo oficial na busca")
    t = norm(titulo)
    # prefere vídeo com o título no nome e sem "ao vivo"
    cands.sort(key=lambda e: (t not in norm(e.get("title", "")), "ao vivo" in norm(e.get("title", ""))))
    return f"https://www.youtube.com/watch?v={cands[0]['id']}"


def achar_soundcloud(titulo: str, artista: str) -> str:
    """Alternativa quando o YouTube bloqueia: primeiro resultado do SoundCloud com o título no nome."""
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist"}
    with yt_dlp.YoutubeDL(opts) as ydl:
        res = ydl.extract_info(f"scsearch10:{artista} {titulo}", download=False)
    t = norm(titulo)
    for e in res.get("entries", []):
        nome = e.get("title", "") or ""
        dur = e.get("duration") or 0
        if t in norm(nome) and (not dur or 90 <= dur <= 420) and not RUIM_NO_TITULO.search(nome):
            return e.get("url") or e.get("webpage_url")
    raise RuntimeError("não achei no SoundCloud")


def baixar(m: dict, url: str | None = None) -> None:
    url = url or m.get("url") or achar_video(m["titulo"], m["artista"])
    cmd = [PY, "kbr_tool.py", "--url", url, "--id", m["id"], "--title", m["titulo"], "--artist", m["artista"],
           "--genre", m["genero"], "--start", m["inicio"], "--end", m["fim"],
           "--vocal-mode", "none", "--anti-copyright", "none"]
    r = subprocess.run(cmd, cwd=AQUI, capture_output=True, text=True, encoding="utf-8", errors="replace")
    saida = (r.stdout or "") + (r.stderr or "")
    if "not a bot" in saida.lower() or "sign in to confirm" in saida.lower():
        raise Bloqueado("YouTube pediu confirmação de robô")
    if "http error 403" in saida.lower() and "soundcloud" not in url:
        raise Bloqueado("YouTube recusou o download (403)")  # processar() tenta o SoundCloud
    if r.returncode != 0:
        raise RuntimeError("kbr_tool falhou: " + saida.strip().splitlines()[-1][:160] if saida.strip() else "kbr_tool falhou")


def linhas_da_letra(lua: str) -> list[str]:
    return re.findall(r'texto = "([^"]*)"', lua)


def aplicar_trocas(lua_path: pathlib.Path, trocas: list[dict]) -> list[str]:
    """Troca as palavras da curadoria e devolve os palavrões que sobraram na letra do trecho."""
    lua = lua_path.read_text(encoding="utf-8")
    for t in trocas:
        orig, nova = t.get("original", ""), t.get("nova", "")
        if orig:
            lua = re.sub(rf"(?i)\b{re.escape(orig)}\b", nova, lua)
    lua_path.write_text(lua, encoding="utf-8")
    texto = " " + norm(" ".join(linhas_da_letra(lua))) + " "
    return [p.strip() for p in PALAVROES if norm(p) in texto]


def midi(id_: str) -> dict:
    rel = SAIDA_MIDI / id_ / "relatorio.json"
    clip = SAIDA_KBR / f"{id_}.mp3"
    if not (rel.exists() and rel.stat().st_mtime > clip.stat().st_mtime):
        subprocess.run([PY, "-u", "midi_v2.py", "--lote", "--refazer", "--so", id_], cwd=AQUI,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not rel.exists():
        raise RuntimeError("midi_v2 não gerou relatório (corte não achado no original?)")
    return json.loads(rel.read_text(encoding="utf-8"))


def processar(m: dict) -> dict:
    reg = {"id": m["id"], "titulo": m["titulo"], "artista": m["artista"], "genero": m["genero"],
           "status": "falhou", "motivo": "", "acordes": None, "golpes": None, "assetId": None,
           "lua": str(SAIDA_KBR / f"{m['id']}.lua").replace("\\", "/"), "conferir": bool(m.get("conferir"))}
    arquivos = [SAIDA_KBR / f"{m['id']}{s}" for s in ("_original.mp3", ".mp3", ".lua")]
    if not all(p.exists() for p in arquivos):
        try:
            baixar(m)
            time.sleep(ESPERA_ENTRE_DOWNLOADS)  # só o YouTube precisa de pausa
        except Bloqueado:
            log(f"  YouTube bloqueado; tentando {m['id']} no SoundCloud")
            baixar(m, achar_soundcloud(m["titulo"], m["artista"]))
    lua_path = arquivos[2]
    if not lua_path.exists() or len(linhas_da_letra(lua_path.read_text(encoding="utf-8"))) < 2:
        reg["motivo"] = "sem letra sincronizada no lrclib"
        return reg
    sobra = aplicar_trocas(lua_path, m.get("trocas") or [])
    rel = midi(m["id"])
    med = rel.get("medidas", {})
    reg["acordes"] = med.get("acordes_iguais")
    reg["golpes"] = med.get("golpes_no_tempo")
    golpes = int(str(reg["golpes"] or "0").rstrip("%"))
    if sobra:
        reg["status"], reg["motivo"] = "ouvir", "palavrão na letra do trecho: " + ", ".join(sobra)
    elif m["genero"] not in GENEROS_DO_JOGO:
        reg["status"], reg["motivo"] = "ouvir", f"gênero {m['genero']} não existe no jogo"
    elif (reg["acordes"] or 0) >= 0.84 and golpes >= 80:
        reg["status"] = "pronta"
    else:
        reg["status"], reg["motivo"] = "ouvir", "abaixo do controle (acordes ≥ 0,84 e golpes ≥ 80%)"
    return reg


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--curadoria", type=pathlib.Path, required=True)
    ap.add_argument("--registro", type=pathlib.Path, required=True)
    ap.add_argument("--pular", type=pathlib.Path, nargs="*", default=[], help="registros de lotes anteriores")
    ap.add_argument("--so", nargs="*", help="só estes ids")
    ap.add_argument("--parte", default="1/1", help="i/n: pega só a parte i de n da fila (para rodar n terminais ao mesmo tempo)")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    musicas = json.loads(a.curadoria.read_text(encoding="utf-8"))["musicas"]
    registro = json.loads(a.registro.read_text(encoding="utf-8")) if a.registro.exists() else []
    feitos = set(FEITOS) | {r["id"] for r in registro}
    for p in a.pular:
        if p.exists():
            feitos |= {r["id"] for r in json.loads(p.read_text(encoding="utf-8"))}
    fila = [m for m in musicas if m["id"] not in feitos and m.get("adequacao") != "descartar"
            and (not a.so or m["id"] in a.so)]
    i, n_partes = (int(x) for x in a.parte.split("/"))
    fila = fila[i - 1::n_partes]
    log(f"{len(fila)} músicas na fila (parte {a.parte})")

    bloqueios = 0
    for n, m in enumerate(fila, 1):
        while True:
            try:
                reg = processar(m)
                bloqueios = 0
                break
            except Bloqueado:
                bloqueios += 1
                if bloqueios > 3:
                    log("YouTube continua bloqueando; parei. Rode de novo mais tarde: ele retoma de onde parou.")
                    return
                log(f"YouTube bloqueou ({bloqueios}/3); esperando {ESPERA_BLOQUEIO // 60} min...")
                time.sleep(ESPERA_BLOQUEIO)
            except Exception as e:  # noqa: BLE001
                reg = {"id": m["id"], "titulo": m["titulo"], "artista": m["artista"], "genero": m["genero"],
                       "status": "falhou", "motivo": str(e)[:200], "acordes": None, "golpes": None,
                       "assetId": None, "lua": None, "conferir": bool(m.get("conferir"))}
                break
        registro.append(reg)
        a.registro.parent.mkdir(parents=True, exist_ok=True)
        a.registro.write_text(json.dumps(registro, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"[{n}/{len(fila)}] {m['id']}: {reg['status']} {reg.get('golpes') or ''} {reg['motivo']}")

    contagem = {}
    for r in registro:
        contagem[r["status"]] = contagem.get(r["status"], 0) + 1
    log(f"FIM. {contagem}")


if __name__ == "__main__":
    main()
