# raw/ —— 原始数据放在这里

这个文件夹里的数据不进版本库，需要你自己放进来。放好之后应该是这样：

```
raw/
├── rb5xgkozvjtmwrft.dta.zip      Capital IQ 交易数据（1.1 GB）
├── z3icmcdmzzsnaec9.dta.zip      Capital IQ 代码对照表（0.6 GB）
└── dropbox_dataset/              Dropbox 文件夹 "MA_Claude Processing" 的内容
    ├── tnic3/tnic3_data.txt
    ├── tnic_all/tnic_all_data.zip
    ├── TNIC3HHIdata/TNIC3HHIdata.txt
    ├── FluidityData/FluidityData.txt
    ├── cik_gvkey/cik_gvkey.pq
    └── wrds/
        ├── Compustat Fundamentals Annual.csv
        ├── Compustat CRSP Link.csv
        ├── Compustat CRSP Link_All Linking Types.csv
        ├── CRSP Stock Header Information.csv
        ├── Monthly Stock File.csv
        └── WRDS SEC Analytics Suite_Historical GVKEY-CIK Link Table.dta
```

注意两点：

- Dropbox 文件夹下载后名字是 `MA_Claude Processing`，请把它改名为 `dropbox_dataset`，使 `raw/dropbox_dataset/tnic3/tnic3_data.txt` 这个路径存在。
- **Python 流程**直接读压缩包，三个 zip 都不用解压。
- **Stata 流程**不能读压缩包，需要先解压下面三个文件（共约 82 GB），解压到原地即可：
  - `rb5xgkozvjtmwrft.dta.zip` → `raw/rb5xgkozvjtmwrft.dta`（43 GB）
  - `z3icmcdmzzsnaec9.dta.zip` → `raw/z3icmcdmzzsnaec9.dta`（16 GB）
  - `dropbox_dataset/tnic_all/tnic_all_data.zip` → `raw/dropbox_dataset/tnic_all/tnic_all_data/tnicall1988.txt` … `tnicall2023.txt`（23 GB）

如果手头没有这些文件，也可以用 `code/python/` 里的三个下载脚本从原来的 Dropbox 链接重新下载（在 `raw/` 目录里运行）：

```bash
cd raw
python ../code/python/process_data.py
python ../code/python/fetch_ciq_symbols.py
python ../code/python/fetch_folder.py
```
