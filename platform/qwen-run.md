# Local visual baseline

The model sees the same Russian prompt, transcript and six-frame storyboard as the hosted prompt-only baseline. The weights come from Qwen3.5-4B, quantized to Q4_K_M by Unsloth, with its FP16 visual projector. The checkpoint is evaluated directly with llama.cpp. Per-window predictions include the raw model output plus a separate validity flag, so the evaluator can count malformed intervals.

[Quantized weights](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/tree/e87f176479d0855a907a41277aca2f8ee7a09523) · [Base model](https://huggingface.co/Qwen/Qwen3.5-4B)

## Reproduction

Test machine: Apple M5, 16 GB unified memory, llama.cpp build 11429 (d81235049). The client fixes the temperature at zero and the seed at 17, switches thinking off, and requests schema-constrained JSON. Each window is submitted independently. Timing uses seconds relative to the window.

```sh
llama-server -m Qwen3.5-4B-Q4_K_M.gguf -mm mmproj-F16.gguf -ngl 99 -c 8192 -np 2 \
  --host 127.0.0.1 --port 18142 --alias Qwen3.5-4B-Q4_K_M --reasoning off --no-webui
# From the project root, in another shell:
python3 qwen.py --out runs/qwen.jsonl
```

| File | Expected SHA-256 |
| --- | --- |
| Qwen3.5-4B-Q4_K_M.gguf | `00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4` |
| mmproj-F16.gguf | `cd88edcf8d031894960bb0c9c5b9b7e1fea6ebee02b9f7ce925a00d12891f864` |

Only model output marked as ready with 15–30 seconds of valid local bounds can yield a product clip. Rejected windows, invalid intervals and poor selections are retained in the run file.

## Held-out result

Qwen rejected all 15 windows in the held-out eight-minute fixture (60 s windows, 30 s stride). All responses satisfied the output constraints. The eight non-overlapping windows with scripted labels contain four positives and four negatives, yielding four correct verdicts, zero recovered positives and zero recommended clips. There are no paired positive predictions on which to estimate boundary error for this stream. [Raw test outputs](qwen-test.jsonl)

Across the full 53-window corpus every output was a valid rejection. On the eight labeled test windows, replacing the storyboard with a neutral image of identical dimensions changed zero verdicts. Both arms recovered 0 of 4 scripted positives. These counts describe the staged fixtures and the frozen prompt. [Paired result](qwen-ablation-results.json) · [Raw neutral outputs](qwen-neutral-test.jsonl)

```sh
python3 qwen.py --neutral --windows platform/qwen-ablation-windows.jsonl --out platform/qwen-neutral-test.jsonl
python3 platform/qwen_ablation.py
```
