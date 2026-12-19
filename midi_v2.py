"""MIDI v2: refaz o instrumental de um trecho de música com instrumentos virtuais.

Duas versões para comparar de ouvido:
  A (transcricao): separa os instrumentos (Demucs 6 faixas), transcreve cada um (Basic Pitch),
                   limpa e encaixa na batida, e toca com a SoundFont.
  B (arranjo):     detecta os acordes e a batida e toca um arranjo novo no estilo escolhido.

Roda no ambiente C:/Users/claud/kbr_env/venv (Python 3.12; Basic Pitch não roda no 3.14):
  C:/Users/claud/kbr_env/venv/Scripts/python.exe midi_v2.py --entrada X.mp3 --inicio 26 --duracao 24 \
      --id asa_branca_01 --estilo forro
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import warnings

import imageio_ffmpeg
import librosa
import numpy as np
import pretty_midi
import pyloudnorm
import soundfile as sf

warnings.filterwarnings("ignore")

AMBIENTE = pathlib.Path("C:/Users/claud/kbr_env")
FLUIDSYNTH = next(AMBIENTE.glob("fluidsynth/*/bin/fluidsynth.exe"), None)
SOUNDFONT = AMBIENTE / "soundfonts" / "GeneralUser-GS.sf2"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
SR = 44100

# Programas General MIDI por estilo
ESTILOS = {
    "forro": {"baixo": 33, "piano": 21, "guitarra": 24, "outros": 21, "guia": 73, "acorde": 21},
    "pop": {"baixo": 33, "piano": 0, "guitarra": 25, "outros": 48, "guia": 73, "acorde": 0},
    "rock": {"baixo": 33, "piano": 0, "guitarra": 29, "outros": 48, "guia": 80, "acorde": 29},
    "funk": {"baixo": 38, "piano": 4, "guitarra": 27, "outros": 81, "guia": 80, "acorde": 4},
}
# faixa de notas aceitável por instrumento (MIDI)
FAIXA = {"baixo": (28, 60), "piano": (40, 96), "guitarra": (40, 88), "outros": (40, 96), "guia": (55, 84)}


# ---------------------------------------------------------------- utilidades
def ffmpeg(*args: str) -> None:
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", *args], check=True)


def cortar(entrada: pathlib.Path, inicio: float, duracao: float, saida: pathlib.Path) -> None:
    ffmpeg("-ss", f"{inicio:.3f}", "-t", f"{duracao:.3f}", "-i", str(entrada), "-ar", str(SR), "-ac", "2", str(saida))


def separar(trecho: pathlib.Path, pasta: pathlib.Path) -> dict[str, pathlib.Path]:
    import demucs.separate

    base = pasta / "htdemucs_6s" / trecho.stem
    if (base / "vocals.wav").exists():
        return {n: base / f"{n}.wav" for n in ("drums", "bass", "guitar", "piano", "other", "vocals")}
    demucs.separate.main(["-n", "htdemucs_6s", "-o", str(pasta), str(trecho)])
    base = pasta / "htdemucs_6s" / trecho.stem
    return {n: base / f"{n}.wav" for n in ("drums", "bass", "guitar", "piano", "other", "vocals")}


def carregar(p: pathlib.Path, sr: int = 22050) -> np.ndarray:
    y, _ = librosa.load(str(p), sr=sr, mono=True)
    return y


class Grade:
    """Batidas do trecho: converte posição em batidas <-> segundos e encaixa notas."""

    def __init__(self, batidas: np.ndarray, duracao: float):
        if len(batidas) < 2:
            batidas = np.arange(0, duracao, 0.5)
        passo = float(np.median(np.diff(batidas)))
        antes = np.arange(batidas[0] - passo, -passo, -passo)[::-1]
        depois = np.arange(batidas[-1] + passo, duracao + 2 * passo, passo)
        self.t = np.concatenate([antes, batidas, depois])
        self.passo = passo

    def seg(self, pos: float) -> float:
        return float(np.interp(pos, np.arange(len(self.t)), self.t))

    def pos(self, s: float) -> float:
        return float(np.interp(s, self.t, np.arange(len(self.t))))

    def encaixar(self, s: float, divisao: int = 4) -> float:
        return self.seg(round(self.pos(s) * divisao) / divisao)

    @property
    def bpm(self) -> float:
        return 60.0 / self.passo


def achar_batida(stems: dict[str, pathlib.Path], duracao: float) -> Grade:
    y = carregar(stems["drums"]) + 0.6 * carregar(stems["bass"])
    _, quadros = librosa.beat.beat_track(y=y, sr=22050, units="frames")
    return Grade(librosa.frames_to_time(quadros, sr=22050), duracao)


# ---------------------------------------------------------------- versão A: transcrição
def transcrever(stem: pathlib.Path, nome: str) -> list[tuple[float, float, int, float]]:
    from basic_pitch import ICASSP_2022_MODEL_PATH
    from basic_pitch.inference import predict

    lo, hi = FAIXA[nome]
    _, _, notas = predict(
        str(stem), ICASSP_2022_MODEL_PATH,
        onset_threshold=0.55 if nome != "baixo" else 0.5, frame_threshold=0.35,
        minimum_note_length=90, minimum_frequency=pretty_midi.note_number_to_hz(lo),
        maximum_frequency=pretty_midi.note_number_to_hz(hi), melodia_trick=True,
    )
    return [(float(s), float(e), int(p), float(a)) for s, e, p, a, *_ in notas]


def limpar(notas, grade: Grade, nome: str, monofonico: bool, max_vozes: int = 4):
    lo, hi = FAIXA[nome]
    saida = []
    for s, e, p, a in notas:
        if not lo <= p <= hi:
            continue
        s2 = grade.encaixar(s)
        e2 = max(grade.encaixar(e), s2 + grade.passo / 4)
        if e2 - s2 < 0.07:
            continue
        saida.append([s2, e2, p, a])
    saida.sort()
    # junta repetições da mesma nota que se sobrepõem
    juntas = []
    for n in saida:
        ant = next((j for j in reversed(juntas[-8:]) if j[2] == n[2] and j[1] >= n[0] - 0.02), None)
        if ant:
            ant[1] = max(ant[1], n[1])
            ant[3] = max(ant[3], n[3])
        else:
            juntas.append(n)
    # limita vozes simultâneas (fica com as mais fortes)
    final = []
    for n in juntas:
        soando = [m for m in final if m[0] <= n[0] < m[1]]
        limite = 1 if monofonico else max_vozes
        if len(soando) >= limite:
            fraca = min(soando, key=lambda m: m[3])
            if fraca[3] >= n[3]:
                continue
            fraca[1] = n[0]  # corta a fraca no começo da nova
        final.append(n)
    return [n for n in final if n[1] - n[0] >= 0.06]


def bateria_por_inicios(stem: pathlib.Path, grade: Grade, estilo: str) -> list[tuple[float, int, int]]:
    y = carregar(stem)
    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=256))
    f = librosa.fft_frequencies(sr=22050, n_fft=2048)
    bandas = {"bumbo": (20, 150), "caixa": (180, 2500), "prato": (6000, 11000)}
    mapa = {
        "forro": {"bumbo": 36, "caixa": 64, "prato": 80},  # zabumba grave, conga, triângulo
        "funk": {"bumbo": 36, "caixa": 39, "prato": 42},
    }.get(estilo, {"bumbo": 36, "caixa": 38, "prato": 42})
    golpes = []
    for nome, (a, b) in bandas.items():
        env = librosa.onset.onset_strength(S=librosa.amplitude_to_db(S[(f >= a) & (f < b)]), sr=22050, hop_length=256)
        quadros = librosa.onset.onset_detect(onset_envelope=env, sr=22050, hop_length=256, backtrack=False,
                                             delta=0.25 if nome != "prato" else 0.2)
        forca = env[quadros] / (env.max() + 1e-9)
        for q, fz in zip(quadros, forca):
            t = grade.encaixar(librosa.frames_to_time(q, sr=22050, hop_length=256))
            golpes.append((t, mapa[nome], int(60 + 60 * min(1.0, fz))))
    # um golpe por peça por subdivisão
    unico = {(round(t, 3), p): v for t, p, v in golpes}
    return [(t, p, v) for (t, p), v in sorted(unico.items())]


def versao_transcricao(stems, grade: Grade, estilo: str, duracao: float) -> pretty_midi.PrettyMIDI:
    prog = ESTILOS[estilo]
    pm = pretty_midi.PrettyMIDI(initial_tempo=grade.bpm)
    for stem, nome, mono, vel in (("bass", "baixo", True, 1.0), ("piano", "piano", False, 0.85),
                                  ("guitar", "guitarra", False, 0.8), ("other", "outros", False, 0.7),
                                  ("vocals", "guia", True, 0.45)):
        notas = limpar(transcrever(stems[stem], nome), grade, nome, mono)
        if not notas:
            continue
        inst = pretty_midi.Instrument(program=prog[nome], name=nome)
        for s, e, p, a in notas:
            if s >= duracao:
                continue
            inst.notes.append(pretty_midi.Note(int(np.clip(40 + 70 * a, 35, 110) * vel), p, s, min(e, duracao)))
        pm.instruments.append(inst)
    bat = pretty_midi.Instrument(program=0, is_drum=True, name="bateria")
    for t, p, v in bateria_por_inicios(stems["drums"], grade, estilo):
        if t < duracao:
            bat.notes.append(pretty_midi.Note(v, p, t, t + 0.1))
    pm.instruments.append(bat)
    return pm


# ---------------------------------------------------------------- versão B: arranjo por acordes
NOMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def acordes_por_batida(stems, grade: Grade, duracao: float) -> list[tuple[int, bool]]:
    hop = 512
    y = carregar(stems["piano"]) + carregar(stems["guitar"]) + carregar(stems["other"])
    yb = carregar(stems["bass"])
    croma = librosa.feature.chroma_cqt(y=y, sr=22050, hop_length=hop)
    cromab = librosa.feature.chroma_cqt(y=yb, sr=22050, hop_length=hop)
    tempos = librosa.frames_to_time(np.arange(croma.shape[1]), sr=22050, hop_length=hop)
    modelos = []
    for r in range(12):
        for menor in (False, True):
            m = np.zeros(12)
            m[[r, (r + (3 if menor else 4)) % 12, (r + 7) % 12]] = [1.0, 0.8, 0.8]
            modelos.append((r, menor, m / np.linalg.norm(m)))
    n_bat = int(np.ceil(grade.pos(duracao)))
    escolhas = []
    for i in range(n_bat):
        a, b = grade.seg(i), grade.seg(i + 1)
        sel = (tempos >= a) & (tempos < b)
        if not sel.any():
            escolhas.append(escolhas[-1] if escolhas else (0, False))
            continue
        c = croma[:, sel].mean(axis=1) + 0.7 * cromab[:, sel].mean(axis=1)
        c = c / (np.linalg.norm(c) + 1e-9)
        r, menor, _ = max(modelos, key=lambda m: float(m[2] @ c))
        escolhas.append((r, menor))
    # suaviza: acorde que dura só 1 batida entre dois iguais vira o vizinho
    for i in range(1, len(escolhas) - 1):
        if escolhas[i - 1] == escolhas[i + 1] != escolhas[i]:
            escolhas[i] = escolhas[i - 1]
    return escolhas


def triade(r: int, menor: bool, base: int) -> list[int]:
    notas = [r, r + (3 if menor else 4), r + 7]
    return sorted(base + ((n - base) % 12) for n in notas)


def versao_arranjo(stems, grade: Grade, estilo: str, duracao: float, guia: pretty_midi.Instrument | None):
    prog = ESTILOS[estilo]
    acordes = acordes_por_batida(stems, grade, duracao)
    pm = pretty_midi.PrettyMIDI(initial_tempo=grade.bpm)
    baixo = pretty_midi.Instrument(program=prog["baixo"], name="baixo")
    harm = pretty_midi.Instrument(program=prog["acorde"], name="acordes")
    pad = pretty_midi.Instrument(program=48, name="cordas")
    bat = pretty_midi.Instrument(program=0, is_drum=True, name="bateria")

    def nota(inst, p, a, b, v):
        s, e = grade.seg(a), grade.seg(b)
        if s < duracao:
            inst.notes.append(pretty_midi.Note(int(v), int(p), s, min(e, duracao)))

    for i, (r, menor) in enumerate(acordes):
        raiz = 36 + ((r - 36) % 12)  # raiz do baixo entre C2 e B2
        quinta = raiz + 7 if raiz + 7 <= 52 else raiz - 5
        acorde = triade(r, menor, 55)
        if estilo == "forro":
            # baião: zabumba no 1 e no "a" do 1, baixo acompanhando; sanfona em golpes curtos; triângulo em semicolcheias
            nota(baixo, raiz, i, i + 0.7, 100)
            nota(baixo, raiz if i % 2 == 0 else quinta, i + 0.75, i + 1, 85)
            for p in acorde:
                nota(harm, p, i, i + 0.45, 78)
                nota(harm, p, i + 0.5, i + 0.95, 70)
            if i % 2 == 0:
                nota(bat, 36, i, i + 0.1, 105)
                nota(bat, 36, i + 0.75, i + 0.85, 90)
            else:
                nota(bat, 64, i, i + 0.1, 85)
            for k in range(4):
                nota(bat, 81 if k == 0 else 80, i + k / 4, i + k / 4 + 0.05, 75 if k == 0 else 55)
        else:
            # pop/rock: baixo em colcheias, acorde por batida, cordas segurando, bateria básica
            nota(baixo, raiz, i, i + 0.45, 95)
            nota(baixo, raiz, i + 0.5, i + 0.95, 80)
            for p in acorde:
                nota(harm, p, i, i + 0.9, 72 if i % 2 == 0 else 62)
            if i == 0 or acordes[i - 1] != (r, menor):
                fim = i + 1
                while fim < len(acordes) and acordes[fim] == (r, menor):
                    fim += 1
                for p in triade(r, menor, 60):
                    nota(pad, p, i, fim, 50)
            bat_pos = i % 4
            if bat_pos in (0, 2):
                nota(bat, 36, i, i + 0.1, 100)
            else:
                nota(bat, 38, i, i + 0.1, 95)
            nota(bat, 42, i, i + 0.05, 70)
            nota(bat, 42, i + 0.5, i + 0.55, 55)
    pm.instruments += [baixo, harm, bat] + ([pad] if estilo != "forro" else [])
    if guia is not None:
        pm.instruments.append(guia)
    return pm, acordes


# ---------------------------------------------------------------- tocar, mixar, medir
def tocar(pm: pretty_midi.PrettyMIDI, mid: pathlib.Path, wav: pathlib.Path, duracao: float) -> np.ndarray:
    pm.write(str(mid))
    subprocess.run([str(FLUIDSYNTH), "-ni", "-q", "-g", "0.6", "-r", str(SR), "-F", str(wav), str(SOUNDFONT), str(mid)],
                   check=True, capture_output=True)
    y, sr = sf.read(str(wav), always_2d=True)
    n = int(duracao * SR)
    y = y[:n] if len(y) >= n else np.vstack([y, np.zeros((n - len(y), y.shape[1]))])
    # volume padrão -14 LUFS e pico abaixo de -1 dBFS
    medidor = pyloudnorm.Meter(SR)
    y = pyloudnorm.normalize.loudness(y, medidor.integrated_loudness(y), -14.0)
    pico = np.max(np.abs(y))
    if pico > 0.89:
        y = y * (0.89 / pico)
    fade = int(0.3 * SR)
    y[-fade:] *= np.linspace(1, 0, fade)[:, None]
    sf.write(str(wav), y, SR)
    return y


def desvio_golpes(render: pathlib.Path, stems) -> tuple[float, float]:
    """Mediana (s) da distância de cada golpe tocado ao golpe mais próximo do original, e % a até 40 ms."""
    inst = sum(carregar(stems[k]) for k in ("drums", "bass", "guitar", "piano", "other"))
    oi = librosa.onset.onset_detect(y=inst, sr=22050, units="time")
    orr = librosa.onset.onset_detect(y=carregar(render), sr=22050, units="time")
    if len(oi) == 0 or len(orr) == 0:
        return 0.0, 0.0
    d = np.array([t - oi[np.argmin(np.abs(oi - t))] for t in orr])
    return float(np.median(d)), float(np.mean(np.abs(d) < 0.04))


def tocar_alinhado(pm: pretty_midi.PrettyMIDI, mid: pathlib.Path, wav: pathlib.Path, stems, duracao: float) -> None:
    """Toca, mede o atraso do ataque dos instrumentos e, se passar de 15 ms, desloca as notas e toca de novo."""
    tocar(pm, mid, wav, duracao)
    atraso, _ = desvio_golpes(wav, stems)
    if abs(atraso) > 0.015:
        for inst in pm.instruments:
            for n in inst.notes:
                n.start, n.end = max(0.0, n.start - atraso), max(0.05, n.end - atraso)
        tocar(pm, mid, wav, duracao)


def medir(render: pathlib.Path, stems) -> dict:
    inst = sum(carregar(stems[k]) for k in ("drums", "bass", "guitar", "piano", "other"))
    ren = carregar(render)
    n = min(len(inst), len(ren))
    inst, ren = inst[:n], ren[:n]
    ca = librosa.feature.chroma_cqt(y=inst, sr=22050)
    cb = librosa.feature.chroma_cqt(y=ren, sr=22050)
    k = min(ca.shape[1], cb.shape[1])
    cos = np.sum(ca[:, :k] * cb[:, :k], axis=0) / (np.linalg.norm(ca[:, :k], axis=0) * np.linalg.norm(cb[:, :k], axis=0) + 1e-9)
    atraso, no_tempo = desvio_golpes(render, stems)
    return {"acordes_iguais": round(float(np.mean(cos)), 3), "atraso_golpes_ms": round(atraso * 1000),
            "golpes_no_tempo": f"{round(no_tempo * 100)}%"}


def para_mp3(wav: pathlib.Path) -> pathlib.Path:
    mp3 = wav.with_suffix(".mp3")
    ffmpeg("-i", str(wav), "-codec:a", "libmp3lame", "-b:a", "192k", str(mp3))
    return mp3


# ---------------------------------------------------------------- principal
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--entrada", required=True, type=pathlib.Path)
    ap.add_argument("--inicio", type=float, default=0.0)
    ap.add_argument("--duracao", type=float, required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--estilo", choices=sorted(ESTILOS), default="pop")
    ap.add_argument("--saida", type=pathlib.Path, default=pathlib.Path("music/midi_v2"))
    a = ap.parse_args()

    pasta = a.saida / a.id
    pasta.mkdir(parents=True, exist_ok=True)
    trecho = pasta / "trecho.wav"
    cortar(a.entrada, a.inicio, a.duracao, trecho)
    stems = separar(trecho, pasta / "stems")
    grade = achar_batida(stems, a.duracao)

    pm_a = versao_transcricao(stems, grade, a.estilo, a.duracao)
    guia = next((i for i in pm_a.instruments if i.name == "guia"), None)
    tocar_alinhado(pm_a, pasta / "A_transcricao.mid", pasta / "A_transcricao.wav", stems, a.duracao)
    pm_b, acordes = versao_arranjo(stems, grade, a.estilo, a.duracao, guia)
    tocar_alinhado(pm_b, pasta / "B_arranjo.mid", pasta / "B_arranjo.wav", stems, a.duracao)

    relatorio = {
        "id": a.id, "estilo": a.estilo, "bpm": round(grade.bpm, 1),
        "acordes": [NOMES[r] + ("m" if m else "") for r, m in acordes],
        "A_transcricao": medir(pasta / "A_transcricao.wav", stems),
        "B_arranjo": medir(pasta / "B_arranjo.wav", stems),
        "notas_A": {i.name: len(i.notes) for i in pm_a.instruments},
    }
    for nome in ("A_transcricao", "B_arranjo"):
        para_mp3(pasta / f"{nome}.wav")
    (pasta / "relatorio.json").write_text(json.dumps(relatorio, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(relatorio, ensure_ascii=False))


if __name__ == "__main__":
    main()
