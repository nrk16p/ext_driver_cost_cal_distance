import os
import pandas as pd
from pymongo import MongoClient, UpdateOne

# -----------------------
# LOAD FROM MONGO
# -----------------------
def load_mongo_to_df(
    mongo_uri: str,
    db_name: str,
    collection_name: str,
    query: dict = None
):
    client = MongoClient(mongo_uri)
    db = client[db_name]
    collection = db[collection_name]

    if query is None:
        query = {}

    cursor = collection.find(query)
    df = pd.DataFrame(list(cursor))

    if "_id" in df.columns:
        df["_id"] = df["_id"].astype(str)

    return df


# -----------------------
# MAIN
# -----------------------
mongo_uri = os.getenv("MONGO_URI")

if not mongo_uri:
    raise ValueError("❌ MONGO_URI not set")

df = load_mongo_to_df(
    mongo_uri=mongo_uri,
    db_name="atms",
    collection_name="drivercost_tail"
)

print("📊 Raw rows:", len(df))

# -----------------------
# SELECT COLUMNS (❌ removed เลขรถ)
# -----------------------
df = df[
    [
        'ออก LDT', 'บริการ', 'LDT', 'ประเภทรถร่วม',
        'หัว', 'หาง', 'ระยะทางลูกค้า', 'ตีเปล่า',
        'ระยะทางรถหนัก', 'ขึ้นเขาหนัก', 'ขึ้นเขาสูงหนัก',
        'สำรอง', 'ระยะทางรถเบา', 'ขึ้นเขาเบา',
        'ขึ้นเขาสูงเบา'
    ]
]

# -----------------------
# DATE (FIXED 🔥)
# -----------------------
df["ออก LDT"] = pd.to_datetime(
    df["ออก LDT"],
    dayfirst=True,   # 👈 FIX (handle mixed format)
    errors="coerce"
)

df["month_year"] = df["ออก LDT"].dt.strftime("%Y-%m")

# ❗ remove bad dates (important)
df = df.dropna(subset=["month_year"])

print("📅 Months after parsing:")
print(df["month_year"].value_counts().sort_index())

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
# HEAD (no vehicle_no)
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
# TAIL (no vehicle_no)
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