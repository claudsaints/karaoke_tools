# Resumo do Projeto — KBR Karaoke Tool

Sistema localizado em `C:\Users\claud\OneDrive\Desktop\karaoke_br\kbr_system`.

---

## 1. Objetivo
Criar um sistema unificado com **interface gráfica (GUI)** — e suporte opcional a linha de comando (CLI) — que automatize em um único lugar todo o preparo de músicas de karaokê para o seu jogo no **Roblox**: baixar/carregar áudio, buscar a letra sincronizada, cortar o trecho desejado, remover vocais, aplicar proteção anti-copyright e exportar tanto o **MP3** quanto a **tabela Lua** pronta para colar no jogo.

---

## 2. O Porquê
Antes, o fluxo era manual, lento e dependia de várias ferramentas (e de IA para refazer contas de tempo):
* Baixar o vídeo do YouTube e converter para MP3 separadamente.
* Procurar o arquivo `.lrc` manualmente e escolher o trecho.
* Cortar o áudio em outro programa.
* **Recalcular os timestamps do LRC na mão**, pois o arquivo original começa no tempo da música inteira e o jogo precisa do trecho começando em `0.0s` mantendo os intervalos relativos.
* Lidar com **vazamento de vocal** em métodos simples de subtração estéreo.
* Lidar com **bloqueios de copyright do Roblox** sem estragar a legibilidade do instrumental.

---

## 3. Como Funciona (Fluxo Completo)
```text
[URL YouTube ou MP3 Local] ──► [Metadados + Busca de Playback no YouTube]
                                          │
[API lrclib.net ou .LRC]   ──► [Tabela de Versos]
                                          │
             ┌────────────────────────────┴────────────────────────────┐
             ▼                                                         ▼
[Corte do Áudio (Início/Fim manual ou auto)]        [Recorte dos Versos + Offset/Delay]
             │                                                         │
[Remoção de Vocal (opcional: IA ou FFmpeg)]                            │
             │                                                         │
[1 Efeito Anti-Copyright (opcional, exclusivo)]                        │
             │                                                         ▼
             ▼                                          [Ajuste p/ 0.0s + escala de tempo]
     [Áudio MP3 final]                                                 │
             └────────────────────────────┬────────────────────────────┘
                                          ▼
                   music/generated_output/ (<id>.mp3, <id>.lua,
                           <id>_adjusted.lrc, <id>_sync.json, <id>.mid)
```

1. **Entrada de áudio:** Cola uma URL do YouTube (identifica título/artista/duração automaticamente ou busca versões de *playback/karaokê* já sem voz) ou carrega um arquivo local (`.mp3`, `.wav`, `.m4a`, `.aac`, `.ogg`).
2. **Obtenção da letra:** Consulta a API pública do `lrclib.net` (com headers customizados) ou abre um `.lrc` local, exibindo cada verso com seu tempo original em uma tabela.
3. **Corte desacoplado:** Você pode marcar o 1º e o último verso da letra de forma **independente** do corte do áudio (útil para manter uma introdução instrumental). Uma checkbox ativa/desativa a sincronização automática, e o campo **Offset/Delay (s)** corrige diferenças entre o vídeo do YouTube e o `.lrc`.
4. **Remoção de vocal (opcional):** Escolhe entre desativado, dois modelos de **IA neural** (Demucs / Audio Separator) ou dois filtros rápidos via FFmpeg.
5. **Anti-Copyright (exclusivo — apenas 1 por vez):** Para não degradar o som acumulando filtros, você escolhe no máximo **uma** técnica (e, no caso do Nightcore, os tempos da letra são divididos automaticamente por `1.05`).
6. **Exportação:** Gera o código Lua no padrão exato de `format.txt`, com botões para copiar o código com 1 clique, ouvir/parar o áudio cortado e abrir a pasta de saída.

---

## 4. Tudo o que Foi Construído

| Arquivo | Papel no sistema |
| :--- | :--- |
| `doit.txt` | Documento inicial de design do fluxo. |
| `ffmpeg_utils.py` | Resolve o binário do FFmpeg via `imageio-ffmpeg` e injeta `ffmpeg.exe` no `PATH` (evita exigir instalação manual no Windows e garante compatibilidade com o `audio-separator`). |
| `downloader.py` | Usa `yt-dlp` para extrair metadados, pesquisar versões de karaokê/playback (`search_youtube_karaoke`) e baixar o áudio em MP3 (192 kbps). |
| `lyric_fetcher.py` | Consome `https://lrclib.net/api/search` e faz o parse/formatação das tags `[mm:ss.xx]`. |
| `clipper.py` | Corta o áudio com precisão usando FFmpeg + `libmp3lame`. |
| `vocal_remover.py` | 4 modos: **Demucs IA** (`htdemucs`, `--two-stems vocals`), **Audio Separator IA** (`UVR-MDX-NET-Inst_HQ_3.onnx`), **Agressivo** (3 bandas + corte de formantes em 2.4 kHz + cancelamento central) e **Padrão** (cancelamento estéreo preservando graves `<150 Hz`). |
| `audio_effects.py` | Efeitos anti-copyright mutuamente exclusivos: **Pitch Up (+1 semitom)**, **Pitch Down (-1 semitom)**, **Ambiência de Palco (reverb + stereo widening)**, **Lo-Fi Vintage (tape warmth)**, **Nightcore (+5%)** e chamada para o **Sintetizador MIDI**. |
| `midi_converter.py` | Transcrição em **4 faixas no mesmo `.mid`** via STFT/`scipy.signal.find_peaks`: **Baixo** (`35–220 Hz`), **Harmonia/Acordes** (até 3 notas simultâneas, `180–1200 Hz`), **Melodia Principal** (`260–2400 Hz`) e **Bateria** (bumbo e chimbal). Depois sintetiza as 4 camadas de volta para MP3. |
| `lua_generator.py` | Faz `slugify` do ID, recalcula os tempos (normalizando o 1º verso para `0.0s`, com suporte a `offset_sec` e `time_scale`) e exporta `<song_id>.lua`, `<song_id>_adjusted.lrc` e `<song_id>_sync.json`. |
| `gui.py` | Interface Tkinter com 5 seções: fonte de áudio, metadados Roblox, tabela de versos + corte desacoplado, opções de remoção vocal / anti-copyright e preview/cópia do código Lua. Processamento roda em thread separada para não travar a janela. |
| `kbr_tool.py` | Ponto de entrada unificado (abre a GUI se não houver argumentos, ou executa via CLI com `--url`/`--input`, `--vocal-mode`, `--anti-copyright`, `--v-start`, `--v-end`, `--offset`). |
| `iniciar_karaoke.bat` | Atalho Windows para abrir a GUI com dois cliques. |
| `requirements.txt` | Dependências atualizadas (`yt-dlp`, `requests`, `imageio-ffmpeg`, `pretty_midi`, `mido`, `numpy`, `scipy`, `torch`, `torchaudio`, `demucs`, `onnxruntime`, `audio-separator`, `librosa`). |
| `test_workflow.py` | Suíte de testes automatizados (FFmpeg, `slugify`, corte desacoplado/Lua, efeitos anti-copyright, remoção vocal FFmpeg e MIDI multi-instrumental). |

---

## 5. Como Usar
* **GUI (recomendado):** dois cliques em `iniciar_karaoke.bat` ou `python gui.py`.
* **CLI:**
  ```bash
  python kbr_tool.py --url "URL_DO_YOUTUBE" --title "João e Maria" --artist "Chico Buarque" --start 01:15 --end 02:07 --vocal-mode demucs --anti-copyright pitch_up
  ```
* **Saídas:** salvas automaticamente em `music/generated_output/`.

---

## 6. Estado Atual e Pontos de Atenção
* **Testado e passando:** `test_workflow.py` passou para FFmpeg, `slugify`, corte desacoplado + geração Lua, efeitos anti-copyright, remoção vocal via FFmpeg e pipeline MIDI multi-instrumental.
* **Ainda não testado ponta a ponta com áudio real:** a inferência real do **Demucs** (`htdemucs`) e do **Audio Separator** (`UVR-MDX-NET-Inst_HQ_3.onnx`) — na primeira execução eles vão baixar os pesos do modelo e rodar em CPU (mais lento que FFmpeg, mas com qualidade bem superior). Além disso, no `audio-separator` foram instaladas dependências manualmente para contornar o erro de build do `diffq-fixed` no Python 3.14.
* **Documentação desatualizada:** o `README.md` ainda descreve a primeira versão do projeto (antes dos novos efeitos anti-copyright, corte desacoplado, MIDI 4 faixas, Demucs e Audio Separator).
* **Pasta antiga:** a pasta `C:\Users\claud\OneDrive\Desktop\kbr_system` não existe mais; o projeto está em `C:\Users\claud\OneDrive\Desktop\karaoke_br\kbr_system`.
