import pandas as pd

COLS = ["InvoiceNo", "StockCode", "Description", "Quantity", "InvoiceDate", "UnitPrice",
        "CustomerID", "Country"]


def make_raw(rows):
    return pd.DataFrame(rows, columns=COLS)
