# Co-op Clip Editor

[Watch and compare the clips](https://yafufig.github.io/coop-clip-editor/demo/) · [48-second walkthrough](https://yafufig.github.io/coop-clip-editor/demo/walkthrough.mp4) · [Evaluation results](review/reference_results.json) · [Reviewer instructions](review/README.md)

A Russian-speaking co-op editor gets up to three 15–30 second clips per recording. Each proposed cut should establish the players' intention and show the outcome. The demo plays actual exported cuts, shows the surrounding window and supports blind ratings. Playback requires no API key.

## Real multiplayer recordings

The field dataset adds 31 minutes of original Russian multiplayer audio, timed captions, 31 non-overlapping windows and 10 machine-proposed cuts. The public review sheet links to exact source timestamps. [Field dataset and blind-review sheet](field/README.md)

## What was measured

The pilot contains 28 scripted episodes across three rendered sessions (28 minutes). Each session belongs wholly to train, development or test. Six sampled frames and timestamped Russian dialogue are provided for each of 53 overlapping windows. The test session contains 15 candidate windows and eight non-overlapping, scenario-labelled windows. Four of the eight have a positive reference. Game mechanics recur across sessions. This small, controlled benchmark does not establish performance on real creator streams or audience retention.

| Prompt-only timing format (development only) | Correct verdicts | Invalid responses | Mean absolute start/end error |
| --- | ---: | ---: | ---: |
| Seconds | 7/8 | 0/8 | 2.17 s |
| Indexed text such as [T05] | 7/8 | 0/8 | 2.33 s |

Boundary errors above use the same three positives recovered by both runs. The indexed markers are text supplied to the model. The tokenizer and model weights are frozen. [Paired timing results](platform/timing-results.json)

The audio baseline picks the highest-energy interval. The prompted GPT-6.1-Terra run sees only the storyboard and transcript. On the eight labelled test windows it got 6/8 verdicts right, including two of the four positive clips, with zero false positives. Loudness recovered all four positives and also accepted all four negatives. Both have a ready-class F1 of 0.667. Local Qwen3.5-4B in Q4_K_M quantization rejected all 15 test candidates, including the four labelled positives. Its test verdict accuracy was 4/8 and it offered zero clips. [Local model and inference settings](platform/qwen-run.md)

With a uniform grey image replacing the six frames and the same transcripts, GPT-6.1-Terra rejected all eight labelled windows. Its real-frame run correctly recovered two additional positives. The evidence comes from one scripted session. [Matched visual ablation](platform/gpt-vision-results.json)

The human endpoint counts picks accepted without timing edits out of three slots per test recording. Independent editor votes are pending. [Reference chart](review/reference_results.svg) · [Human score status](review/clip_results.json)

## Data and Adaption

[Original 20-row multimodal upload](platform/original.jsonl) · [Source videos and attribution](sources.md) · [External Minetest excerpt](external/README.md)

The upload includes 12 train and 8 development windows with Russian instructions, six-frame JPEG boards, expected completions and stable IDs. The eight held-out episodes are excluded. Fixture references are programmed event times, and the two voices are synthesized. This pilot is below the project's 1,200-row threshold for matched LoRA training. No LoRA is reported. The separate real-speech pilot completed Adaptive Data on 20 windows. Positive decisions increased from 10 to 17. All ten previously positive windows retained the original proposed payoff, with edited cut boundaries. [Paired results and run receipt](field/ru/adaption.md) This page is a working research release.

## Reproduce

Python 3, Pillow, FFmpeg and ffprobe suffice for preparing boards, computing the audio baseline and building the static demo. The released media and predictions are included.

```sh
python3 prepare.py prepare
python3 evaluate.py split
python3 evaluate.py loudness
python3 evaluate.py score-reference --methods loudness base-vlm qwen
python3 evaluate.py prepare-review --methods loudness base-vlm qwen
python3 demo.py
python3 -m http.server 8000
```

Open /demo/ on the local server. To score a new recording, add a source to the manifest with its group and SRT, then rebuild the windows. For recorded speech, transcribe.py accepts a local multilingual whisper.cpp model. To repeat the hosted VLM experiment, authenticate the Codex CLI, run infer.py with --out runs/base-vlm.jsonl, and repeat with --mode tokens on platform/timing-dev.jsonl. Data sent to the model consists of one storyboard and the corresponding transcript per request.

With the Adaption SDK and ADAPTION_API_KEY available, platform/adapt.py uploads the pilot and obtains its credit quote. Re-run with --max-credits and the same state file to launch within the indicated budget and download the export. platform/compare.py compares export columns with the immutable originals. The audit instructions cover the separate blind editorial assessment. [Official Adaption walkthrough](https://docs.adaptionlabs.ai/runbooks/adaptive-data-app-walkthrough)

## Credits and release

Original pilot scripts, boards, synthetic audio, annotations and game scenes were created for this project and are released under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Attribute them to Co-op Clip Editor. The external Minetest excerpt retains its attribution and CC BY-SA 3.0 license. Participant credits and the separate registration verification are pending team confirmation.
