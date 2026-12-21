import json, pathlib, shutil, subprocess, sys
base = pathlib.Path(r"C:/Users/claud/OneDrive/Desktop/karaoke_br/kbr_system")
"""Refaz o MIDI de músicas já cortadas com +5 s no fim. Uso: python refazer_com_folga.py id1 id2 ..."""
ids = sys.argv[1:]
for i in ids:
    d = base/"music/midi_v2"/i
    r = json.loads((d/"relatorio.json").read_text(encoding="utf-8"))
    if r.get("folga") == 5:
        print(i, "ja refeita"); continue
    for p in ("stems", "trecho.wav"):
        q = d/p
        shutil.rmtree(q) if q.is_dir() else q.unlink(missing_ok=True)
    dur = r["duracao"] + 5
    subprocess.run([sys.executable, "-u", "midi_v2.py", "--entrada", f"music/generated_output/{i}_original.mp3",
                    "--inicio", str(r["inicio"]), "--duracao", str(dur), "--id", i, "--estilo", r["estilo"]],
                   cwd=base, check=True, capture_output=True)
    r2 = json.loads((d/"relatorio.json").read_text(encoding="utf-8")); r2["folga"] = 5
    (d/"relatorio.json").write_text(json.dumps(r2, ensure_ascii=False, indent=1), encoding="utf-8")
    print(i, r2["duracao"], r2["medidas"], flush=True)
