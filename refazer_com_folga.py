import json, pathlib, shutil, subprocess, sys
base = pathlib.Path(r"C:/Users/claud/OneDrive/Desktop/karaoke_br/kbr_system")
ids = ["eu_te_seguro_01","tubaroes_01","ignora_01","cadeira_cativa_01","peao_todo_tatuado_01","morena_01","p_do_pecado_01","jetski_01"]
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
