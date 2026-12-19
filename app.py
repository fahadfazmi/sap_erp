import math
import sqlite3
import time
from pathlib import Path

import pandas as pd
import streamlit as st

st.set_page_config(page_title="SAP ERP", layout="wide")

DB_PATH = Path(__file__).parent / "data" / "sap_erp.db"

st.title("SAP ERP")


@st.dialog("Invoice")
def invoice_dialog():
    uploaded_file = st.file_uploader("Upload Excel Document", type=["xlsx", "xls"])

    if st.button("Save", disabled=uploaded_file is None):
        df = pd.read_excel(uploaded_file, dtype={"Account": str, "Document Number": str})

        required_cols = {"Account", "Customer Name", "Document Number", "Amount in doc", "Due Date"}
        if not required_cols.issubset(df.columns):
            st.error(
                "Excel file must contain 'Account', 'Customer Name', 'Document Number', 'Amount in doc', and 'Due Date' columns."
            )
            return

        customers = (
            df[["Account", "Customer Name"]]
            .dropna(subset=["Account", "Customer Name"])
            .assign(
                Account=lambda d: d["Account"].astype(str).str.strip(),
                **{"Customer Name": lambda d: d["Customer Name"].astype(str).str.strip()},
            )
            .drop_duplicates(subset=["Account"])
        )
        customer_rows = list(zip(customers["Account"], customers["Customer Name"]))

        invoices = (
            df[["Document Number", "Account", "Amount in doc", "Due Date"]]
            .dropna(subset=["Document Number", "Account", "Amount in doc", "Due Date"])
            .assign(
                **{
                    "Document Number": lambda d: d["Document Number"].astype(str).str.strip(),
                    "Account": lambda d: d["Account"].astype(str).str.strip(),
                    "Amount in doc": lambda d: pd.to_numeric(d["Amount in doc"], errors="coerce"),
                    "Due Date": lambda d: pd.to_datetime(d["Due Date"]).dt.strftime("%Y-%m-%d"),
                }
            )
            .dropna(subset=["Amount in doc", "Due Date"])
            .drop_duplicates(subset=["Document Number"])
        )
        invoice_rows = list(
            zip(
                invoices["Document Number"],
                invoices["Account"],
                invoices["Amount in doc"].astype(float),
                invoices["Due Date"],
            )
        )

        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.executemany(
                """
                INSERT INTO Customer (CuxAccNo, Name)
                VALUES (?, ?)
                ON CONFLICT(CuxAccNo) DO UPDATE SET Name = excluded.Name
                """,
                customer_rows,
            )
            cur = conn.executemany(
                """
                INSERT OR IGNORE INTO Invoice (InvDocNo, CuxAccNo, Amount, DueDate)
                VALUES (?, ?, ?, ?)
                """,
                invoice_rows,
            )
            added_count = cur.rowcount

            uploaded_doc_nos = [row[0] for row in invoice_rows]
            paid_count = 0
            if uploaded_doc_nos:
                placeholders = ",".join("?" for _ in uploaded_doc_nos)
                paid_cur = conn.execute(
                    f"""
                    UPDATE Invoice
                    SET Status = 1
                    WHERE Status = 0 AND InvDocNo NOT IN ({placeholders})
                    """,
                    uploaded_doc_nos,
                )
                paid_count = paid_cur.rowcount

            conn.commit()

        st.success(
            f"Statement processed successfully: {len(customer_rows)} customer accounts updated, "
            f"{added_count} new open invoices recorded, and {paid_count} cleared invoices marked as paid."
        )
        time.sleep(2)
        st.rerun()


@st.dialog("Customer Transactions", width="large")
def customer_transactions_dialog(cux_acc_no: str, customer_name: str):
    st.subheader(f"{customer_name} ({cux_acc_no})")
    with sqlite3.connect(DB_PATH) as conn:
        tx_df = pd.read_sql_query(
            """
            SELECT
                InvDocNo AS "Document Number",
                Amount,
                DueDate AS "Due Date",
                CASE WHEN Status = 1 THEN 'Paid' ELSE 'Not Paid' END AS "Status"
            FROM Invoice
            WHERE CuxAccNo = ?
            ORDER BY DueDate, InvDocNo
            """,
            conn,
            params=(cux_acc_no,),
        )

    if tx_df.empty:
        st.info("No transactions found for this customer.")
    else:
        st.dataframe(
            tx_df,
            hide_index=True,
            width="stretch",
            column_config={
                "Amount": st.column_config.NumberColumn(format="%.2f"),
            },
        )


if st.button("Invoice"):
    invoice_dialog()

st.subheader("Customer Unpaid Invoices")

with sqlite3.connect(DB_PATH) as conn:
    report_df = pd.read_sql_query(
        """
        SELECT
            c.CuxAccNo,
            c.Name AS "Customer Name",
            COUNT(CASE WHEN i.Status = 0 THEN 1 END) AS "Unpaid Invoices",
            COALESCE(SUM(CASE WHEN i.Status = 0 THEN i.Amount ELSE 0 END), 0.0) AS "Unpaid Amount"
        FROM Customer c
        LEFT JOIN Invoice i ON c.CuxAccNo = i.CuxAccNo
        GROUP BY c.CuxAccNo, c.Name
        ORDER BY c.Name
        """,
        conn,
    )

if report_df.empty:
    st.info("No customer records found.")
else:
    search_query = st.text_input(
        "Search",
        placeholder="Search by customer name or account number...",
        label_visibility="collapsed",
    ).strip()

    if search_query != st.session_state.get("last_search_query", ""):
        st.session_state["last_search_query"] = search_query
        st.session_state["customer_page"] = 1

    if search_query:
        mask = report_df["Customer Name"].str.contains(search_query, case=False, na=False) | report_df[
            "CuxAccNo"
        ].str.contains(search_query, case=False, na=False)
        filtered_df = report_df[mask]
    else:
        filtered_df = report_df

    if filtered_df.empty:
        st.info("No matching customers found.")
    else:
        if "customer_page" not in st.session_state:
            st.session_state["customer_page"] = 1

        ctrl_cols = st.columns([1.5, 1, 2, 1], vertical_alignment="center")
        page_size = ctrl_cols[0].selectbox("Rows per page", [10, 25, 50], index=0)
        total_rows = len(filtered_df)
        total_pages = max(1, math.ceil(total_rows / page_size))

        if st.session_state["customer_page"] > total_pages:
            st.session_state["customer_page"] = total_pages

        current_page = st.session_state["customer_page"]

        if ctrl_cols[1].button("Previous", disabled=current_page <= 1, width="stretch"):
            st.session_state["customer_page"] = current_page - 1
            st.rerun()

        ctrl_cols[2].markdown(
            f"<div style='text-align:center'>Page <b>{current_page}</b> of <b>{total_pages}</b> ({total_rows} customers)</div>",
            unsafe_allow_html=True,
        )

        if ctrl_cols[3].button("Next", disabled=current_page >= total_pages, width="stretch"):
            st.session_state["customer_page"] = current_page + 1
            st.rerun()

        start_idx = (current_page - 1) * page_size
        end_idx = start_idx + page_size
        page_df = filtered_df.iloc[start_idx:end_idx]

        col_widths = [1.2, 3, 1.2, 1.5, 1]
        headers = st.columns(col_widths)
        headers[0].markdown("**Account**")
        headers[1].markdown("**Customer Name**")
        headers[2].markdown("**Unpaid Invoices**")
        headers[3].markdown("**Unpaid Amount**")
        headers[4].markdown("**Action**")

        for _, row in page_df.iterrows():
            cols = st.columns(col_widths, vertical_alignment="center")
            cols[0].write(row["CuxAccNo"])
            cols[1].write(row["Customer Name"])
            cols[2].write(int(row["Unpaid Invoices"]))
            cols[3].write(f"{row['Unpaid Amount']:,.2f}")
            if cols[4].button("View", key=f"view_{row['CuxAccNo']}", width="stretch"):
                customer_transactions_dialog(row["CuxAccNo"], row["Customer Name"])
