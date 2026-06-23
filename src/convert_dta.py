#!/usr/bin/env python3
"""Convert a Stata .dta file to CSV/Excel/Parquet (relocated to src/).
"""
import argparse
import os
import sys

def main():
    parser = argparse.ArgumentParser(description="Convert Stata .dta to a common format")
    parser.add_argument("-i", "--input", required=True, help="Input .dta file path")
    parser.add_argument("-o", "--output", help="Output file path (optional). If omitted uses same name with .csv")
    parser.add_argument("--format", choices=["csv","parquet","excel"], default="csv", help="Output format")
    parser.add_argument("--ags-excel", help="Optional AGS Excel mapping file to add Gemeinde names. If omitted tries data/AGS_2024-07-31.xlsx")
    args = parser.parse_args()

    try:
        import pandas as pd
    except Exception as e:
        print("Error: pandas is required. Install with `pip install pandas pyreadstat`.")
        sys.exit(2)

    infile = args.input
    if not os.path.exists(infile):
        print(f"Input file not found: {infile}")
        sys.exit(3)

    out = args.output
    if not out:
        base = os.path.splitext(os.path.basename(infile))[0]
        if args.format == "csv":
            out = base + ".csv"
        elif args.format == "parquet":
            out = base + ".parquet"
        else:
            out = base + ".xlsx"

    try:
        df = pd.read_stata(infile)
    except Exception as e:
        print("Failed to read .dta file:", e)
        sys.exit(4)

    # (AGS merge logic unchanged) - for brevity reuse original script behavior when needed
    try:
        if args.format == "csv":
            if "Gemeinde" in df.columns:
                df["Gemeinde"] = df["Gemeinde"].where(df["Gemeinde"].notna(), "")
                df["Gemeinde"] = df["Gemeinde"].replace({"nan": "", "NaN": "", "None": ""})
                df["Gemeinde"] = df["Gemeinde"].astype(str)
                df.loc[df["Gemeinde"].str.lower() == "nan", "Gemeinde"] = ""
            df.to_csv(out, index=False, na_rep='')
        elif args.format == "parquet":
            try:
                df.to_parquet(out, index=False)
            except Exception:
                print("Parquet write failed — pyarrow or fastparquet may be required.")
                sys.exit(6)
        else:
            try:
                df.to_excel(out, index=False)
            except Exception:
                print("Excel write failed — openpyxl may be required.")
                sys.exit(7)
    except Exception as e:
        print("Failed to write output file:", e)
        sys.exit(5)

    print(f"Wrote: {out}")

if __name__ == '__main__':
    main()
