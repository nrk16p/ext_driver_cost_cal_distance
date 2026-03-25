import requests
import io
import re
import urllib.parse
import warnings
import urllib3
import logging
import pandas as pd
from pathlib import Path
from typing import List, Dict, Optional
from pymongo import MongoClient
from datetime import datetime
from bs4 import BeautifulSoup

# ── GLOBAL SETTINGS ─────────────────────────────────────
warnings.simplefilter("ignore", urllib3.exceptions.InsecureRequestWarning)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)

# ── HELPERS ─────────────────────────────────────────────

def _absolutize(href: str, base_url: str) -> str:
    return urllib.parse.urljoin(base_url, href)


def _fetch_index_page(session: requests.Session,
                      headers: dict,
                      params: dict,
                      index_url: str) -> str:

    r = session.get(index_url,
                    params=params,
                    headers=headers,
                    verify=False,
                    timeout=60)
    r.raise_for_status()
    return r.text


def _parse_download_links(html: str,
                          base_url: str) -> List[Dict[str, str]]:

    DL_RE = re.compile(r"/cms/file/download/id/(\d+)")
    soup = BeautifulSoup(html, "html.parser")

    items = []

    for tr in soup.select("table tr"):
        tds = tr.find_all("td")
        if not tds:
            continue

        a = tds[0].find("a", href=True)
        if not a:
            continue

        m = DL_RE.search(a["href"])
        if not m:
            continue

        items.append({
            "download_id": m.group(1),
            "download_url": _absolutize(a["href"], base_url),
            "title": a.get_text(strip=True),
        })

    # Deduplicate
    seen, uniq = set(), []
    for it in items:
        if it["download_id"] not in seen:
            uniq.append(it)
            seen.add(it["download_id"])

    return uniq


def _download_excel(session: requests.Session,
                    url: str,
                    headers: dict) -> pd.DataFrame:

    r = session.get(url,
                    headers=headers,
                    verify=False,
                    timeout=60)

    r.raise_for_status()

    # Validate Excel
    content_type = r.headers.get("Content-Type", "")
    if "excel" not in content_type and "sheet" not in content_type:
        logging.error("❌ Not Excel file")
        logging.error(r.text[:300])
        raise RuntimeError("Downloaded content is not Excel")

    with io.BytesIO(r.content) as f:
        return pd.read_excel(
            f,
            sheet_name=0,
            dtype=str,
            skiprows=1
        )


# ── MAIN FUNCTION ──────────────────────────────────────

def run_drivercost(
    year: str,
    month: str,
    phpsessid: str,
    base_url: str,
    index_url: str,
    mongo_uri: str,
    db_name: str,
    collection_name: str
) -> Optional[pd.DataFrame]:

    # Setup local save path
    base_dir = Path("/tmp") if Path("/tmp").exists() else Path.cwd()
    save_dir = base_dir / "data"
    save_dir.mkdir(parents=True, exist_ok=True)

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Referer": index_url,
        "Origin": base_url,
        "Cookie": f"PHPSESSID={phpsessid}",
    }

    params = {
        "type": "monthly-driver-cost",
        "use_as": "batch-report",
        "year": year,
        "month": month,
        "ref_id": "1",
        "search_fields": "year,month",
        "submit": "ค้นหา",
    }

    with requests.Session() as s:

        logging.info(f"🔍 Searching report {month}/{year}")

        html = _fetch_index_page(
            s, headers, params, index_url
        )

        links = _parse_download_links(html, base_url)

        if not links:
            raise RuntimeError("❌ No reports found. Check PHPSESSID.")

        logging.info(
            "📁 Found %d file(s)",
            len(links)
        )

        dfs = []

        for it in links:
            logging.info(
                f"⬇ Downloading {it['title']}"
            )

            df = _download_excel(
                s,
                it["download_url"],
                headers
            )

            # Add metadata
            df["download_id"] = it["download_id"]
            df["report_title"] = it["title"]
            df["year"] = year
            df["month"] = month
            df["mmyy"] = f"{month}/{year}"
            df["etl_loaded_at"] = datetime.utcnow()

            dfs.append(df)

    combined = pd.concat(dfs, ignore_index=True)

    # ── SAVE JSON LOCALLY ───────────────────────────────
    filename = save_dir / f"driver_cost_{year}_{month}.json"

    combined.to_json(
        filename,
        orient="records",
        force_ascii=False
    )

    logging.info("💾 Saved to %s", filename)

    # ── SAVE TO MONGODB ─────────────────────────────────
    try:
        client = MongoClient(mongo_uri)
        db = client[db_name]
        collection = db[collection_name]

        collection.create_index([("mmyy", 1)])

        records = combined.to_dict(orient="records")

        if records:
            delete_result = collection.delete_many(
                {"mmyy": f"{month}/{year}"}
            )

            logging.info(
                "🧹 Deleted %d old records",
                delete_result.deleted_count
            )

            collection.insert_many(
                records,
                ordered=False
            )

            logging.info(
                "✅ Inserted %d records",
                len(records)
            )
        else:
            logging.warning(
                "⚠️ No records to insert"
            )

    except Exception as e:
        logging.error(
            f"❌ MongoDB operation failed: {e}"
        )

    return combined
if __name__ == "__main__":
    import os
    from datetime import datetime

    year = os.getenv("YEAR") or datetime.now().strftime("%Y")
    month = os.getenv("MONTH") or datetime.now().strftime("%m")

    run_drivercost(
        year=year,
        month=month,
        phpsessid=os.getenv("PHPSESSID"),
        base_url=os.getenv("BASE_URL"),
        index_url=os.getenv("INDEX_URL"),
        mongo_uri=os.getenv("MONGO_URI"),
        db_name=os.getenv("DB_NAME"),
        collection_name=os.getenv("COLLECTION_NAME")
    )