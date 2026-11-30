# F-32: Diarization Model Shortlist

**Author:** jonathan · **Date:** 2026-11-30 · **Feature:** F-32 (who spoke when + mute a speaker) · **Status:** for the team to review; the decision row at the end is *Proposed*

**Bottom line:** Use **sherpa-onnx** (Apache-2.0) with its ONNX copy of **pyannote segmentation-3.0** (MIT) and the **WeSpeaker ResNet34-LM VoxCeleb** embedding (CC-BY-4.0 per WeSpeaker) as the `local` backend. It's the only candidate that needs no PyTorch, no Hugging Face token and no gated download, and it ships CPython 3.12 wheels for Windows x64, macOS arm64 and Linux x86_64. Two things need the team before this becomes a decision:
1. **Every candidate's training data has non-permissive parts.** All three use pyannote's segmentation model (or, for community-1, one whose training data isn't stated). segmentation-3.0 was trained partly on MSDWild ("ONLY for research purposes"), on LDC- and ELRA-licensed corpora and on Ego4D, which needs a signed agreement. R-3 kept re-ID weights off the default path for this reason, so the team has to choose: accept this risk for diarization, or ship F-32 with no default model.
2. **No accuracy number is measured.** No candidate has a DER on our clips. sherpa-onnx publishes none at all. The benchmark harness must measure it before this is Accepted.

## TL;DR

- **The handoff table was partly wrong.**
  - Embedding weights are not "Apache-2.0". WeSpeaker's follow their dataset's license, TitaNet's are CC-BY-4.0, and 3D-Speaker states none.
  - pyannote 3.1's pipeline is MIT, but it is gated and needs a token.
  - community-1 doesn't state its training data.
  - Corrected table below.
- **VoxCeleb is not marked research-only, but it isn't clearly open either.**
  - Oxford licenses only the **metadata**, under **CC BY-SA 4.0**. The pages say nothing about commercial use and grant no license for the audio.
  - The audio is "no longer available" from the site.
  - WeSpeaker says its VoxCeleb models are **CC BY 4.0**, citing a mirror's page, not Oxford's.
  - So: not research-only like Market-1501 (R-3), but a residual risk like AdaFace's WebFace4M in R-3.
- **Avoid on the default path:**
  - **CN-Celeb**-trained embeddings: cnceleb.org says "No commerical usage is permitted", though OpenSLR lists CC BY-SA 4.0.
  - Rev's **reverb-diarization** segmentation: sherpa-onnx's own docs say "non-commercial".
  - NeMo **TitaNet**: CC-BY-4.0 weights, but adds LDC corpora (Fisher, Switchboard, SRE) on top of VoxCeleb.
  - The **pyannoteAI** hosted API: paid, and it sends audio to a third party (D-017).
- **pyannote is the fallback.**
  - **community-1** (CC-BY-4.0, pyannote.audio 4.x) is the one to try if sherpa-onnx proves too inaccurate. pyannote's own benchmark says it beats 3.1.
  - The cost: PyTorch ≥ 2.8, torchcodec plus an FFmpeg *shared* build on Windows, a per-person HF token in `.env`, and accepting the gate's conditions.
  - **3.1** has no reason to be picked over community-1 now.

---

## What the project needs (from the code)

- **Python 3.12 only** (`backend/pyproject.toml`: `requires-python = ">=3.12,<3.13"`).
- **No PyTorch by default.** Torch is the optional `cpu` / `cu128` extra. The Analyse button's YuNet faces already run "no GPU, no PyTorch" (the `vision` extra), and many teammates have weak GPUs or none (`docs/ARCHITECTURE.md`, "Compute").
- **Windows, macOS and Linux.** The demo dry runs were on Windows 11. This doc was written on macOS arm64.
- **Turns only, no voiceprints.** `vibe.modules.diarize` caches only speaker ids and times. The cache refuses any kind named `*embedding*` / `voiceprint` (D-017; `modules/cache.py`, `BIOMETRIC_MARKERS`). Any candidate that keeps its embeddings in memory and returns only segments fits.
- **Interface:** an `Analysis` subclass in `diarize.py` that runs the model, relabels speakers `S1..Sn` by first turn and returns `Diarization(...)` (the TODO in `diarize.py`).

---

## Corrected candidate table

Everything here is from the sources below, checked 2026-11-30. "Not stated" means the source says nothing on it.

| | **sherpa-onnx + segmentation-3.0 + WeSpeaker ResNet34-LM** | **pyannote community-1** | **pyannote 3.1** |
|---|---|---|---|
| **Code license** | Apache-2.0 \[1\] | pyannote.audio: MIT \[8\] | pyannote.audio: MIT \[8\] |
| **Weights license** | Segmentation: MIT (CNRS; the `LICENSE` inside sherpa's tarball, checked) \[3\]. Embedding: "follows the license of its corresponding dataset", given as CC BY 4.0 for VoxCeleb \[12\] | Pipeline: CC-BY-4.0 \[5\] | Pipeline: MIT \[6\]. Segmentation-3.0: MIT \[7\] |
| **Segmentation training data** | AISHELL, AliMeeting, AMI, AVA-AVD, DIHARD, Ego4D, MSDWild, REPERE, VoxConverse \[7\] (terms in the next table) | **Not stated** on the card, blog or changelog \[5\]\[10\]\[9\] | Same as segmentation-3.0 \[7\] |
| **Embedding training data** | VoxCeleb (model name and license note) \[12\]\[13\] | Not stated. The card cites "Wespeaker" and VBx clustering but names no model or data \[5\]\[9\] | Not stated on the card. The config is gated, so I couldn't confirm it uses `wespeaker-voxceleb-resnet34-LM` \[6\] |
| **Access** | Plain downloads from GitHub releases; no account, token or terms \[2\]\[3\] | **Gated** (`gated: auto`): log in, accept the conditions and share contact info, then use an HF token in code \[5\]\[11\] | **Gated**: accept the conditions for both 3.1 and segmentation-3.0, plus a token \[6\]\[7\]\[11\] |
| **Offline after download** | Yes (local files) \[4\] | Yes: clone the repo and load from a path \[5\]\[9\] | Not stated on the card \[6\] |
| **Runtime deps** | `sherpa-onnx` → `sherpa-onnx-core` only. **No PyTorch** \[14\] | `torch>=2.8`, `torchaudio>=2.8`, `torchcodec>=0.7`, `lightning`, `pyannoteai-sdk`, `opentelemetry-*` and more \[15\] | Same package (pyannote.audio ≥ 3.1; the latest is 4.1.1) \[6\]\[15\] |
| **FFmpeg** | Not needed (we pass decoded samples; we decode with PyAV) | Needed by torchcodec. **On Windows it must be a "shared" build** \[8\]\[16\] | As community-1 on 4.x |
| **CPU** | Yes; the example config uses `provider="cpu"` \[4\] | Yes: "run on CPU by default", `.to("cuda")` for GPU \[5\] | Yes, same wording \[6\] |
| **Windows** | `cp312-win_amd64` wheel (also win32, win_arm64) \[14\] | Not stated by pyannote. torchcodec ships `win_amd64` wheels, CPU-only \[16\]. No Windows issues found in a search of pyannote's tracker, which isn't conclusive \[17\] | As community-1 |
| **macOS (Apple silicon)** | `cp312-macosx_11_0_arm64` wheel \[14\] | Via PyTorch. 4.1.0 notes fbank on MPS \[9\] | Via PyTorch |
| **Linux** | `cp312-manylinux2014_x86_64` (and aarch64) \[14\] | Via PyTorch | Via PyTorch |
| **Python** | `>=3.7`, cp312 wheels on 2.0.3 \[14\] | `>=3.11` (4.1.0 dropped 3.10) \[9\]\[15\] | As community-1 on 4.x |
| **Number of speakers** | Fixed (`num_clusters`) or found from a threshold (`threshold`, default 0.5) \[4\] | Not checked | Not checked |
| **Published accuracy** | **None.** Only real-time factors on an unnamed machine, e.g. RTF 0.297 for segmentation-3.0 + a 3D-Speaker embedding on a 56.9 s file \[4\] | pyannote's own benchmark across 11 sets, which it says is "much better than" 3.1 (vendor numbers, last updated 2025-09) \[5\] | In the same vendor table \[5\] |

### Segmentation-3.0's training sets (shared by sherpa-onnx and 3.1)

| Dataset | Terms (quoted) | Commercial use |
|---|---|---|
| AISHELL-4 | "License: CC BY-SA 4.0" \[18\] | No NC clause (my reading) |
| AliMeeting | "License: CC BY-SA 4.0" \[19\] | No NC clause (my reading) |
| AMI | "Creative Commons Attribution 4.0" \[20\] | No NC clause |
| AVA-AVD | MIT `LICENSE` on the repo's `dataset/` folder. The AVA videos' own terms weren't checked \[21\] | Not stated for the videos |
| DIHARD III | LDC2022S14, "LDC User Agreement for Non-Members", fee on login \[22\] | Not stated (the agreement PDF wasn't readable) |
| Ego4D | A data-use agreement you sign through a form ("Ego4D-Licenses-Draft.pdf") \[23\] | Not stated (the PDF wasn't readable) |
| **MSDWild** | "The database is **ONLY** for research purposes." \[24\] | **No** |
| REPERE | ELRA-E0044: Non-Commercial, Evaluation, or paid "Commercial Use - ELRA VAR" licenses \[25\] | Only under the paid license |
| VoxConverse | "for research purposes under a Creative Commons Attribution 4.0 International License … The copyright remains with the original owners of the video." \[26\] | Ambiguous |

segmentation-3.0's weights are MIT-licensed by their copyright holder (CNRS) \[3\]\[7\]. Whether that covers models trained on MSDWild, DIHARD or REPERE is a legal question this doc doesn't answer.

### Embedding options inside sherpa-onnx

The `speaker-recongition-models` release (2023-12-08) has 18 embedding models (listed through the GitHub API) \[13\]. "Each model has its own license" \[2\].

| Family (files in the release) | Weights license | Training data | Default path? |
|---|---|---|---|
| **WeSpeaker VoxCeleb**: `wespeaker_en_voxceleb_resnet34{,_LM}`, `resnet152/221/293_LM`, `CAM++{,_LM}` | "follows the license of its corresponding dataset"; VoxCeleb → CC BY 4.0 \[12\]. The pyannote mirror of ResNet34-LM is tagged `cc-by-4.0` and isn't gated \[11\] | VoxCeleb \[12\] | **Yes, recommended** (ResNet34-LM, 26.5 MB) |
| WeSpeaker CN-Celeb: `wespeaker_zh_cnceleb_resnet34{,_LM}` | Follows the dataset; cnceleb.org: "No commerical usage is permitted" \[27\]. OpenSLR says CC BY-SA 4.0 \[28\] | CN-Celeb | **No** |
| 3D-Speaker: `campplus/eres2net/eres2netv2` (zh-cn 3dspeaker, zh-cn 200k "common", en voxceleb) | **Not stated.** The repo is Apache-2.0 for code only \[29\]. The ModelScope pages didn't render, and the HF mirrors returned 401 | 3D-Speaker set (metadata CC BY-SA 4.0, audio license not stated) \[30\]; "200k labeled speakers", dataset unnamed \[29\]; VoxCeleb | Not until the weights license is known |
| NeMo: `nemo_en_titanet_small/large`, `speakernet` | TitaNet-L on HF: CC-BY-4.0 \[31\]. TitaNet-S on NGC: "the license of the NeMo Toolkit" (not fetched) \[32\] | VoxCeleb 1/2, **Fisher, Switchboard**, LibriSpeech, **SRE 2004–2010** (HF lists SRE; NGC lists RIR noise instead) \[31\]\[32\] | No: adds LDC corpora on top of VoxCeleb |

---

## VoxCeleb: research-only or not?

**Not marked research-only, but no license covers the audio.**
- Oxford's VoxCeleb1 and VoxCeleb2 pages: "The provided VoxCeleb metadata is licensed under a Creative Commons Attribution-ShareAlike 4.0 International License." \[33\]
  - That's the metadata (URLs, timestamps, labels).
  - Neither page says "research only", and neither grants or forbids commercial use.
  - Both say the audio, video and metadata "are no longer available from this website".
- WeSpeaker says its VoxCeleb models follow "Creative Commons Attribution 4.0" \[12\]. It cites a KAIST mirror, not Oxford, and that's **BY, not BY-SA**. I didn't read the KAIST page.
- The sibling VoxConverse set, from the same group, adds "The copyright remains with the original owners of the video." \[26\] The VoxCeleb pages I read don't say this.

**Compared with R-3:**
- Re-ID weights were excluded because Market-1501 and MSMT17 are *explicitly* research-only.
- AdaFace was kept with "dataset terms are a residual risk" (WebFace4M).
- VoxCeleb sits with AdaFace, not with re-ID. **MSDWild**, inside segmentation-3.0, sits with re-ID.

---

## Recommendation

**Default path (`local`, `VIBE_BACKEND=local`):** sherpa-onnx `OfflineSpeakerDiarization`, configured with:
- **segmentation:** `sherpa-onnx-pyannote-segmentation-3-0/model.onnx` (MIT), or `model.int8.onnx` if accuracy holds
- **embedding:** `wespeaker_en_voxceleb_resnet34_LM.onnx`
- **clustering:** `FastClusteringConfig(num_clusters=-1, threshold=…)`, with the threshold tuned on our clips, since we never know the speaker count

Why sherpa-onnx over pyannote:
1. **It fits the no-GPU, no-PyTorch path.** It needs one wheel (cp312 on all three OSes) and no torch, torchcodec or FFmpeg shared libraries. It's the same pattern as YuNet in the `vision` extra.
2. **No gate and no token.** pyannote needs each teammate to accept the conditions on Hugging Face and keep a token in `.env`. sherpa-onnx's files are plain downloads, with the MIT `LICENSE` shipped inside the segmentation tarball.
3. **The weights pass D-015's code-and-weights test, but CC-BY-4.0 needs a note.** D-015 names "Apache 2.0 / MIT". The WeSpeaker embedding (CC-BY-4.0) and community-1 (CC-BY-4.0) both need the team to accept CC-BY-4.0 with attribution as permissive. If the team doesn't, community-1 is out too.
4. **Same lineage as pyannote 3.1.** pyannote's segmentation-3.0 and a WeSpeaker ResNet34 VoxCeleb embedding. Its clustering is sherpa's own, not pyannote's.

**Fallback (`local`, opt-in):** pyannote **community-1**, if the benchmark shows sherpa-onnx is too inaccurate on our clips. It would be its own extra (`diarize-pyannote`, needing torch ≥ 2.8). Its training data is unstated, so it doesn't solve the data question below.

**Never on the default path:**
- CN-Celeb embeddings and reverb-diarization (non-commercial)
- TitaNet (LDC corpora)
- the pyannoteAI API (paid, sends audio out; D-017 opt-in at most)

### The question for the team
**Do we accept segmentation-3.0's training data as a residual risk?** It contains MSDWild (research-only) and LDC/ELRA corpora.
- **If yes:** say so in the decision row, as R-3 did for AdaFace, and it stays off any "shippable" claim until someone reviews the terms.
- **If no:** no candidate here qualifies. Every one uses this segmentation model, or one whose data isn't stated. F-32 then ships with `stub` only (replaying cached diarizations made elsewhere) until a segmentation model trained on open data is found.

This is a university project, so research-only terms may be fine for coursework. D-015's intent, though, was a shippable license posture, so the team should say which applies.

### Before this is Accepted (measure, don't estimate)
1. **DER on our own clips.** Add diarization scoring to the benchmark harness (F-09's `SpeechSegment` already has `speaker`). Compare sherpa-onnx (fp32 vs int8, two thresholds) with community-1 on the same clips, and state the hardware.
2. **Speed on a CPU-only laptop and on the 5070.** The sherpa-onnx RTFs above are on an unnamed machine.
3. **Install check on Windows** (`uv add sherpa-onnx` in a clean worktree), since the demo machines include Windows 11.

---

## Proposed decisions-log row (docs/ARCHITECTURE.md), to propose to the team first

| D-028 | 2026-11-30 | Diarization (F-32): the `local` backend is **sherpa-onnx** (Apache-2.0) running pyannote **segmentation-3.0** as ONNX (MIT) with the **WeSpeaker ResNet34-LM VoxCeleb** embedding (CC-BY-4.0 per WeSpeaker), CPU, no PyTorch, no token. **pyannote community-1** (CC-BY-4.0, needs torch ≥ 2.8, torchcodec, a gated HF download and a token) is an opt-in fallback if the benchmark shows sherpa-onnx is too inaccurate. Excluded from the default path: CN-Celeb-trained embeddings and reverb-diarization (non-commercial), TitaNet (LDC training data), the pyannoteAI API (paid, sends audio out). Speaker embeddings stay in memory (D-017: voiceprints are biometric, as `modules/cache.py` already enforces). Author: jonathan | Proposed | The only candidate that installs as one cp312 wheel on Windows, macOS and Linux with no PyTorch or FFmpeg shared libraries, and the only one with no gated download. It extends D-015's list with CC-BY-4.0 (attribution) for weights. **Open:** segmentation-3.0 was trained partly on MSDWild (research-only) and on LDC/ELRA corpora, so the team must accept that as a residual risk (as R-3 did for AdaFace's WebFace4M) or ship F-32 with no default model. VoxCeleb licenses only its metadata (CC BY-SA 4.0) and isn't marked research-only. No DER is measured yet: the benchmark harness must compare it with community-1 on our clips before this is accepted. Write-up: `docs/research/f32-diarization-model.md` |

---

## Caveats

- **Not legal advice.** Quotes are what the pages said on 2026-11-30. Several pages conflict:
  - CN-Celeb: OpenSLR vs cnceleb.org
  - VoxCeleb: CC BY-SA metadata vs WeSpeaker's CC BY
  - TitaNet: HF vs NGC training lists
  - DIHARD III: "free" in 2020 vs an LDC fee now
- **Not read:**
  - The LDC non-members agreement, the Ego4D and MSDWild agreements (PDFs that didn't extract), and the AVA source terms
  - The NeMo Toolkit license that TitaNet-S points to
  - The 3D-Speaker model licenses (ModelScope didn't render)
  - pyannote 3.1's and community-1's `config.yaml` (gated, 401), so which embedding each pipeline uses isn't confirmed
- **Some details came from model-extracted summaries:** the sherpa-onnx PyPI release date (2.0.3, "Nov 22, 2026") and torchcodec's wheel list. The cp312 wheel filenames and the dependency lists were checked directly through the PyPI JSON API.
- **No number in this doc was measured by us.** The RTFs are sherpa-onnx's; the accuracy claims are pyannote's own.

---

## Sources

All checked 2026-11-30.

1. sherpa-onnx repo and LICENSE (Apache-2.0): https://github.com/k2-fsa/sherpa-onnx · https://github.com/k2-fsa/sherpa-onnx/blob/master/LICENSE
2. sherpa-onnx embedding release ("Each model has its own license"): https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models
3. sherpa-onnx segmentation release, plus the `LICENSE` and `README.md` inside `sherpa-onnx-pyannote-segmentation-3-0.tar.bz2` (MIT, CNRS; "converted from https://huggingface.co/pyannote/segmentation-3.0"): https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-segmentation-models
4. sherpa-onnx diarization docs (models, clustering, RTFs) and the Python example: https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/index.html · https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/models.html · https://github.com/k2-fsa/sherpa-onnx/blob/master/python-api-examples/offline-speaker-diarization.py
5. pyannote speaker-diarization-community-1 card: https://huggingface.co/pyannote/speaker-diarization-community-1
6. pyannote speaker-diarization-3.1 card: https://huggingface.co/pyannote/speaker-diarization-3.1
7. pyannote segmentation-3.0 card (training sets, MIT): https://huggingface.co/pyannote/segmentation-3.0
8. pyannote.audio repo, LICENSE (MIT, CNRS) and README (FFmpeg note): https://github.com/pyannote/pyannote-audio · https://github.com/pyannote/pyannote-audio/blob/main/LICENSE
9. pyannote.audio CHANGELOG (4.0.0 torchcodec switch, offline use, VBx; 4.1.0 Python ≥ 3.11, MPS fbank): https://github.com/pyannote/pyannote-audio/blob/main/CHANGELOG.md
10. pyannoteAI blog, community-1: https://www.pyannote.ai/blog/community-1
11. Hugging Face API, gating and license tags: https://huggingface.co/api/models/pyannote/speaker-diarization-community-1 · …/speaker-diarization-3.1 · …/segmentation-3.0 · …/wespeaker-voxceleb-resnet34-LM, and the card https://huggingface.co/pyannote/wespeaker-voxceleb-resnet34-LM
12. WeSpeaker pretrained models and model license: https://github.com/wenet-e2e/wespeaker/blob/master/docs/pretrained.md · LICENSE (Apache-2.0): https://github.com/wenet-e2e/wespeaker/blob/master/LICENSE
13. GitHub API, release asset lists: https://api.github.com/repos/k2-fsa/sherpa-onnx/releases/tags/speaker-recongition-models · https://api.github.com/repos/k2-fsa/sherpa-onnx/releases/tags/speaker-segmentation-models
14. PyPI sherpa-onnx 2.0.3 (wheels, deps): https://pypi.org/project/sherpa-onnx/ · https://pypi.org/pypi/sherpa-onnx/json
15. PyPI pyannote.audio 4.1.1 (Requires-Python, deps): https://pypi.org/project/pyannote.audio/ · https://pypi.org/pypi/pyannote.audio/json
16. torchcodec README and PyPI (CPU wheels on Windows and macOS; FFmpeg "shared" builds on Windows; FFmpeg 4–9): https://github.com/pytorch/torchcodec · https://pypi.org/project/torchcodec/
17. pyannote.audio issue search "windows torchcodec": https://github.com/pyannote/pyannote-audio/issues?q=windows+torchcodec
18. AISHELL-4: https://www.openslr.org/111/
19. AliMeeting: https://www.openslr.org/119/
20. AMI license: https://groups.inf.ed.ac.uk/ami/corpus/license.shtml
21. AVA-AVD: https://github.com/zcxu-eric/AVA-AVD · https://github.com/zcxu-eric/AVA-AVD/blob/main/dataset/LICENSE
22. DIHARD III: https://dihardchallenge.github.io/dihard3/ · https://catalog.ldc.upenn.edu/LDC2022S14
23. Ego4D license: https://ego4ddataset.com/ego4d-license/
24. MSDWild: https://github.com/X-LANCE/MSDWILD
25. REPERE (ELRA-E0044): https://catalogue.elra.info/en-us/repository/browse/ELRA-E0044/
26. VoxConverse: https://github.com/joonson/voxconverse · https://www.robots.ox.ac.uk/~vgg/data/voxconverse/
27. CN-Celeb: https://cnceleb.org/
28. CN-Celeb on OpenSLR: https://www.openslr.org/82/
29. 3D-Speaker repo and LICENSE: https://github.com/modelscope/3D-Speaker · https://github.com/modelscope/3D-Speaker/blob/main/LICENSE
30. 3D-Speaker dataset: https://3dspeaker.github.io/
31. NVIDIA TitaNet-L card: https://huggingface.co/nvidia/speakerverification_en_titanet_large
32. NVIDIA TitaNet-S on NGC: https://catalog.ngc.nvidia.com/orgs/nvidia/teams/nemo/models/titanet_small
33. VoxCeleb: https://www.robots.ox.ac.uk/~vgg/data/voxceleb/ · https://www.robots.ox.ac.uk/~vgg/data/voxceleb/vox1.html · https://www.robots.ox.ac.uk/~vgg/data/voxceleb/vox2.html
