import os
import pandas as pd
from pymongo import MongoClient, UpdateOne

# -----------------------
# LOAD FROM MONGO (FIXED)
# -----------------------
def load_mongo_to_df(
    mongo_uri: str,
    db_name: str,
    collection_name: str,
    year: str,
    month: str
):
    client = MongoClient(mongo_uri)
    db = client[db_name]
    collection = db[collection_name]

    # ✅ filter by month (IMPORTANT)
    query = {"mmyy": f"{month}/{year}"}

    print(f"🔍 Query: {query}")

    # ✅ projection (reduce memory)
    projection = {
        "_id": 0,
        "ออก LDT": 1,
        "บริการ": 1,
        "LDT": 1,
        "ประเภทรถร่วม": 1,
        "หัว": 1,
        "หาง": 1,
        "ระยะทางลูกค้า": 1,
        "ตีเปล่า": 1,
        "ระยะทางรถหนัก": 1,
        "ขึ้นเขาหนัก": 1,
        "ขึ้นเขาสูงหนัก": 1,
        "สำรอง": 1,
        "ระยะทางรถเบา": 1,
        "ขึ้นเขาเบา": 1,
        "ขึ้นเขาสูงเบา": 1
    }

    cursor = collection.find(query, projection)

    df = pd.DataFrame(list(cursor))

    if df.empty:
        print("⚠️ No data found for this month")

    return df


# -----------------------
# MAIN
# -----------------------
mongo_uri = os.getenv("MONGO_URI")
YEAR = os.getenv("YEAR")
MONTH = os.getenv("MONTH")

if not mongo_uri:
    raise ValueError("❌ MONGO_URI not set")

if not YEAR or not MONTH:
    raise ValueError("❌ YEAR / MONTH not set")

df = load_mongo_to_df(
    mongo_uri=mongo_uri,
    db_name="atms",
    collection_name="drivercost_tail",
    year=YEAR,
    month=MONTH
)

print("📊 Raw rows:", len(df))

if df.empty:
    print("⚠️ Skip this month")
    exit(0)

# -----------------------
# DATE
# -----------------------
df["ออก LDT"] = pd.to_datetime(
    df["ออก LDT"],
    dayfirst=True,
    errors="coerce"
)

df["month_year"] = df["ออก LDT"].dt.strftime("%Y-%m")

df = df.dropna(subset=["month_year"])

# -----------------------
# NUMERIC
# -----------------------
sum_cols = [
    'ตีเปล่า',
    'ระยะทางรถหนัก',
    'ขึ้นเขาหนัก',
    'ขึ้นเขาสูงหนัก',
    'สำรอง',
    'ระยะทางรถเบา',
    'ขึ้นเขาเบา',
    'ขึ้นเขาสูงเบา'
]

df[sum_cols] = df[sum_cols].apply(
    pd.to_numeric,
    errors='coerce'
).fillna(0)

# -----------------------
# HEAD
# -----------------------
df_head = (
    df.dropna(subset=["หัว"])
    .groupby(['month_year', 'ประเภทรถร่วม', 'หัว'], as_index=False)[sum_cols]
    .sum()
)

df_head["total_distance"] = df_head[sum_cols].sum(axis=1)

df_head = df_head[
    ['month_year', 'ประเภทรถร่วม', 'หัว', 'total_distance']
].rename(columns={"หัว": "plate"})

df_head["type"] = "head"

# -----------------------
# TAIL
# -----------------------
df_tail = (
    df.dropna(subset=["หาง"])
    .groupby(['month_year', 'ประเภทรถร่วม', 'หาง'], as_index=False)[sum_cols]
    .sum()
)

df_tail["total_distance"] = df_tail[sum_cols].sum(axis=1)

df_tail = df_tail[
    ['month_year', 'ประเภทรถร่วม', 'หาง', 'total_distance']
].rename(columns={"หาง": "plate"})

df_tail["type"] = "tail"

# -----------------------
# COMBINE
# -----------------------
df_all = pd.concat([df_head, df_tail], ignore_index=True)

df_all = df_all.rename(columns={
    "ประเภทรถร่วม": "vehicle_type"
})

df_all["updated_at"] = pd.Timestamp.utcnow()

print("📦 Final rows:", len(df_all))

# -----------------------
# SAVE TO MONGO
# -----------------------
client = MongoClient(mongo_uri)
db = client["atms"]
collection = db["truck_distance_summary"]

collection.create_index(
    [("month_year", 1), ("plate", 1), ("type", 1)],
    unique=True
)

records = df_all.to_dict("records")

operations = [
    UpdateOne(
        {
            "month_year": r["month_year"],
            "plate": r["plate"],
            "type": r["type"]
        },
        {"$set": r},
        upsert=True
    )
    for r in records
]

if operations:
    result = collection.bulk_write(operations, ordered=False)
    print("✅ Inserted:", result.upserted_count)
    print("🔁 Modified:", result.modified_count)

print("🎉 DONE")