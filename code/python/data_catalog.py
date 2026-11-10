"""统一读取 data_parquet/ 下的各张表。

两种用法:

1) pandas（适合中小表，或只读部分列/行）
    from data_catalog import load
    funda = load("comp_funda", columns=["gvkey", "datadate", "at", "sale"])
    tnic  = load("tnic_all", filters=[("year", ">=", 2010)])        # 只读 2010 年以后
    ciq   = load("ciq_transactions",
                 columns=["transactionid", "announceddate", "transactiontype", "tgtcompanyid", "relcompanyid"],
                 filters=[("transactiontype", "==", "Merger/Acquisition")])

2) DuckDB SQL（适合大表合并、聚合；不需要把整张表读进内存）
    from data_catalog import connect
    con = connect()
    con.sql("SELECT year, count(*) FROM tnic_all GROUP BY year ORDER BY year").df()
    con.sql('''
        SELECT t.gvkey1, t.year, avg(f.prodmktfluid) AS peer_fluidity
        FROM tnic3 t JOIN fluidity f ON f.gvkey = t.gvkey2 AND f.year = t.year
        GROUP BY ALL
    ''').df()

数据位置: 默认在环境变量 DATA_PARQUET 指定的目录，否则为当前目录下的 data_parquet/。
"""

import os
from pathlib import Path

import pandas as pd


def data_dir(root=None) -> Path:
    return Path(root or os.environ.get("DATA_PARQUET", "data_parquet"))


def catalog(root=None) -> pd.DataFrame:
    """表清单：表名、路径、行数、列数、主键、来源、说明。"""
    return pd.read_csv(data_dir(root) / "catalog.csv").set_index("table")


def path_of(name: str, root=None) -> Path:
    d = data_dir(root)
    return d / catalog(root).loc[name, "path"]


def load(name: str, columns=None, filters=None, root=None) -> pd.DataFrame:
    """读取一张表为 pandas DataFrame。filters 使用 pyarrow 语法，如 [("year", ">=", 2010)]。"""
    # numpy_nullable: 有缺失值的整数列（如 gvkey、relcompanyid）保持为整数 Int64，而不是变成浮点数
    return pd.read_parquet(path_of(name, root), columns=columns, filters=filters,
                           dtype_backend="numpy_nullable")


def schema(name: str, root=None) -> pd.DataFrame:
    """查看某张表的列名和类型（不读数据）。"""
    import pyarrow.parquet as pq
    p = path_of(name, root)
    f = sorted(p.glob("*.parquet"))[0] if p.is_dir() else p
    s = pq.read_schema(f)
    out = pd.DataFrame({"column": s.names, "type": [str(t) for t in s.types]})
    if name == "ciq_transactions":
        labels = pd.read_csv(data_dir(root) / "ciq_transactions_labels.csv", index_col=0)["label"]
        out["label"] = out["column"].map(labels)
    return out


def connect(root=None, database=":memory:"):
    """返回一个 DuckDB 连接，每张表注册为同名视图。"""
    import duckdb
    con = duckdb.connect(database)
    d = data_dir(root)
    for name, row in catalog(root).iterrows():
        p = d / row["path"]
        pattern = (p / "*.parquet") if p.is_dir() else p
        con.sql(f"CREATE OR REPLACE VIEW {name} AS SELECT * FROM read_parquet('{pattern.as_posix()}')")
    return con


if __name__ == "__main__":
    pd.set_option("display.width", 200)
    print(catalog())
