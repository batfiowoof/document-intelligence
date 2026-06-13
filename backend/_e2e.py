import json
import time

import httpx

BASE = "http://127.0.0.1:8000"
SAMPLE = r"C:\Users\bojid\Projects\document-intelligence\backend\_sample.txt"


def main() -> None:
    # 1. Upload
    with open(SAMPLE, "rb") as f:
        r = httpx.post(
            f"{BASE}/documents",
            files={"file": ("_sample.txt", f, "text/plain")},
            timeout=60,
        )
    r.raise_for_status()
    doc = r.json()
    doc_id = doc["id"]
    print("uploaded:", doc_id, doc["status"])

    # 2. Poll until ready
    for _ in range(60):
        d = httpx.get(f"{BASE}/documents/{doc_id}", timeout=30).json()
        if d["status"] in ("ready", "failed"):
            break
        time.sleep(1)
    print("status:", d["status"], "pages:", d.get("page_count"), "err:", d.get("error"))
    assert d["status"] == "ready", "ingestion did not complete"
    extracted = d["extracted_text"] or ""
    assert extracted, "no extracted_text stored"

    # 3. Stream a query
    question = "How many vacation, sorry, remote days per week are allowed and what are the core hours?"
    citations = []
    answer = ""
    with httpx.stream(
        "POST", f"{BASE}/query", json={"question": question}, timeout=None
    ) as resp:
        event = None
        for line in resp.iter_lines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data = line[5:].strip()
                if event == "citations":
                    citations = json.loads(data)
                elif event == "token":
                    answer += json.loads(data)

    print("\n--- ANSWER ---")
    print(answer)
    print("\n--- CITATIONS ---")
    for c in citations:
        print(
            f"[{c['marker']}] {c['filename']} p.{c['page']} "
            f"chars {c['char_start']}-{c['char_end']} score={c['score']:.3f}"
        )
        # 4. Verify offsets map back into the stored extracted_text
        span = extracted[c["char_start"]:c["char_end"]]
        assert span, "citation offset out of range"

    # Validate the model emitted at least one [n] marker that resolves
    import re

    markers = set(int(m) for m in re.findall(r"\[(\d+)\]", answer))
    resolvable = markers & {c["marker"] for c in citations}
    print("\nmarkers in answer:", sorted(markers), "resolvable:", sorted(resolvable))
    assert resolvable, "no resolvable [n] markers in answer"
    print("\nE2E OK")


if __name__ == "__main__":
    main()
