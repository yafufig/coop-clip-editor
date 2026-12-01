"""Upload, quote, launch once and export the Adaption pilot. Requires the Adaption SDK."""
import argparse
import hashlib
import json
import os
import time
from pathlib import Path

HERE=Path(__file__).resolve().parent
def checkpoint(path,state):
    temp=path.with_suffix(".tmp")
    temp.write_text(json.dumps(state,indent=2))
    temp.replace(path)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-credits",type=int,help="Launch if the quoted total fits this account budget")
    parser.add_argument("--state",type=Path,default=HERE/"run-state.json")
    parser.add_argument("--input", type=Path, default=HERE/"original.jsonl", help="20-row JSONL or Parquet source pilot")
    parser.add_argument("--output", type=Path, default=HERE/"export.jsonl", help="Adapted JSONL destination")
    args=parser.parse_args()
    if not os.getenv("ADAPTION_API_KEY"):
        parser.error("Configure ADAPTION_API_KEY in the process environment")
    from adaption import Adaption
    client=Adaption(max_retries=0)
    original=args.input
    if original.suffix == ".parquet":
        import pyarrow.parquet as pq
        input_rows = pq.read_metadata(original).num_rows
    else:
        input_rows = len(original.read_text().splitlines())
    if input_rows != 20:
        parser.error("--input must have 20 rows for this pilot")
    digest=hashlib.sha256(original.read_bytes()).hexdigest()
    state=json.loads(args.state.read_text()) if args.state.exists() else {"input_sha256":digest}
    if state["input_sha256"]!=digest:
        raise ValueError("This checkpoint belongs to a different input file")
    if "dataset_id" not in state:
        state["dataset_id"]=client.datasets.upload_file(str(original)).dataset_id
        checkpoint(args.state,state)
    dataset=state["dataset_id"]
    cfg=dict(column_mapping={"prompt":"prompt","completion":"completion","image":"image","context":["image"]},
             recipe_specification={"recipes":{"deduplication":False,"reasoning_traces":False}},
             job_specification={"max_rows":20})
    if not state.get("run_id"):
        if state.get("launch_pending"):
            raise RuntimeError("Prior launch has unknown status. Reconcile against dashboard run history before retrying.")
        for _ in range(120):
            status=client.datasets.get_status(dataset)
            if status.status=="failed":
                raise RuntimeError(str(status.error_data))
            if status.row_count==20:
                break
            time.sleep(5)
        else:
            raise TimeoutError("Ingestion did not confirm all 20 rows")
        cost=client.datasets.adapt(dataset,estimate=True,**cfg).estimated_credits_consumed
        state["quoted_credits"]=cost
        checkpoint(args.state,state)
        print(f"Adaption quote: {cost} credits")
        if cost is None or args.max_credits is None or cost>args.max_credits:
            return
        state["launch_pending"]=True
        checkpoint(args.state,state)
        state["run_id"]=client.datasets.adapt(dataset,**cfg).run_id
        state["launch_pending"]=False
        checkpoint(args.state,state)
    result=client.datasets.wait_for_completion(dataset,timeout=3600)
    if result.status!="succeeded":
        raise RuntimeError(str(result.status))
    tmp=args.output.with_suffix(".partial")
    client.datasets.download(dataset,file_format="jsonl").write_to_file(tmp)
    lines=tmp.read_text().splitlines()
    if not lines or not all(isinstance(json.loads(s),dict) for s in lines):
        raise ValueError("Export contains no JSONL records")
    tmp.replace(args.output)
    print(f"Exported {len(lines)} rows")
if __name__=="__main__":
    main()
