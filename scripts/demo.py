"""Exercise the running API. Start the API and supplied stock mock first."""

import json
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def main():
    with httpx.Client(
        base_url="http://127.0.0.1:8000", timeout=60, trust_env=False, headers={"X-User-ID": "S01"}
    ) as client:
        response = client.post(
            "/drafts/process",
            json=json.loads(
                (ROOT / "data-pack_platform/draft_quotes.json").read_text(),
            ),
        )
        response.raise_for_status()
        for row in response.json():
            print(
                f"{row['draft_id']}: {row['status']}, ${row['net_total']:.2f}, "
                f"{row['effective_discount_pct']:.2f}%, approver={row['approver_id']}, "
                f"flags={len(row['specialist_review_flags'])}, duplicate={row['duplicate_of']}"
            )

        for quote_id in ("DQ-24101", "DQ-24106", "DQ-24105"):
            while True:
                response = client.get(f"/quotes/{quote_id}")
                response.raise_for_status()
                detail = response.json()
                state = detail["workflow_status"]
                if state in ("approved", "rejected", "duplicate"):
                    print(f"{quote_id}: {state}")
                    break
                actor = detail["routing"]["approver_id"] if state == "awaiting_approver" else "S01"
                response = client.post(
                    f"/quotes/{quote_id}/decisions",
                    headers={"X-User-ID": actor},
                    json={
                        "decision": "approve",
                        "expected_version": detail["version"],
                        "confirmed_flags": True,
                        "comment": "Demo specialist confirmed line details against the original RFQ",
                    },
                )
                response.raise_for_status()
                print(f"{quote_id}: {actor} {state} -> {response.json()['workflow_status']}")

        response = client.get("/quotes/DQ-24106/audit")
        response.raise_for_status()
        print("Central backup approval audit:")
        print(json.dumps(response.json(), indent=2))


if __name__ == "__main__":
    main()
