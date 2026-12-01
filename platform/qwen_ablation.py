"""Summarize same-window Qwen predictions under real and neutral boards."""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def read(path):
    return {row['window_id']:row for row in map(json.loads, path.read_text().splitlines())}


def summarize(real, neutral, expected):
    ids = {key for key, row in expected.items() if row['split'] == 'test'}
    if set(neutral) != ids or not ids.issubset(real):
        raise ValueError('Neutral predictions must cover exactly the labeled test windows')
    def score(run):
        return {
            'valid_outputs': sum(not run[k]['invalid'] for k in ids),
            'ready': sum(not run[k]['invalid'] and run[k]['verdict'] == 'ready' for k in ids),
            'correct_verdicts': sum(not run[k]['invalid'] and run[k]['verdict'] == expected[k]['verdict'] for k in ids),
            'positive_hits': sum(not run[k]['invalid'] and run[k]['verdict'] == expected[k]['verdict'] == 'ready' for k in ids)
        }
    return {
        'scope': 'eight non-overlapping scripted test windows', 'n':len(ids),
        'reference_positives':sum(expected[k]['verdict']=='ready' for k in ids),
        'real':score(real), 'neutral':score(neutral),
        'changed_verdicts':sum((real[k]['verdict'], real[k]['invalid']) != (neutral[k]['verdict'], neutral[k]['invalid']) for k in ids),
    }


if __name__ == '__main__':
    result=summarize(read(HERE/'qwen-test.jsonl'), read(HERE/'qwen-neutral-test.jsonl'), read(HERE.parent/'data/references.jsonl'))
    print(json.dumps(result, indent=2))
