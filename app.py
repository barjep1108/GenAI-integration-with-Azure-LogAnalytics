import os
import streamlit as st
import pandas as pd
from azure.identity import DefaultAzureCredential
from azure.monitor.query import LogsQueryClient
from openai import AzureOpenAI
from datetime import timedelta

# ---- Configuration ----
AZURE_OPENAI_ENDPOINT = "https://test-openai-barji.openai.azure.com/"
AZURE_OPENAI_DEPLOYMENT = "gpt-4"
WORKSPACE_ID = ""
AZURE_OPENAI_KEY = ""  # optional (if using API key auth)
API_VERSION = "2025-01-01-preview"

# =============================
# 🔐 INIT CLIENTS
# =============================
credential = DefaultAzureCredential()
logs_client = LogsQueryClient(credential)

if AZURE_OPENAI_KEY:
    openai_client = AzureOpenAI(
        azure_endpoint=AZURE_OPENAI_ENDPOINT,
        api_key=AZURE_OPENAI_KEY,
        api_version=API_VERSION
    )
else:
    openai_client = AzureOpenAI(
        azure_endpoint=AZURE_OPENAI_ENDPOINT,
        api_version=API_VERSION,
        azure_ad_token_provider=credential
    )

# =============================
# 🎯 STREAMLIT UI
# =============================
st.title("🔍 Natural Language to KQL Assistant")

query_text = st.text_input(
    "Ask your question about logs:",
    placeholder="e.g., show top 5 URLs by request count"
)


# =============================
# 💬 FUNCTION: Generate KQL
# =============================
def generate_kql(user_query):
    """Use GPT to generate a valid tabular KQL query."""
    system_prompt = """
    You are an expert in Azure Log Analytics (KQL).
    Convert the user query into a valid KQL statement that always returns a TABULAR result.
    Rules:
    1. Only return the KQL query (no explanation).
    2. Always include | take, | project, or | summarize.
    3. Assume data is from the last 1 day.
    4. Prefer these tables if available: AppRequests, AppTraces, SigninLogs, Heartbeat, AzureDiagnostics.
    5. If uncertain, use Heartbeat | take 10 as fallback.
    Examples:
      - "show failed sign-ins" → SigninLogs | where ResultType != 0 | project UserPrincipalName, ResultDescription, TimeGenerated | take 10
      - "show top 5 URLs by request count" → AppRequests | summarize Count = count() by Name | top 5 by Count
      - "show heartbeat data" → Heartbeat | project Computer, TimeGenerated | take 10
    """

    try:
        resp = openai_client.chat.completions.create(
            model=AZURE_OPENAI_DEPLOYMENT,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_query},
            ],
        )
        kql = resp.choices[0].message.content.strip()
        return kql
    except Exception as e:
        st.error(f"Error generating KQL: {e}")
        return None


# =============================
# ⚙️ FUNCTION: Run KQL
# =============================
def run_kql(kql_query):
    """Execute KQL and handle schema/semantic errors gracefully."""
    try:
        result = logs_client.query_workspace(
            workspace_id=WORKSPACE_ID,
            query=kql_query,
            timespan=timedelta(days=1)
        )

        if not result.tables or len(result.tables) == 0:
            st.warning("No data returned for this query.")
            return None

        table = result.tables[0]

        # 🩹 FIX: Handle both string and object-based column definitions
        try:
            column_names = [col.name for col in table.columns]
        except AttributeError:
            column_names = list(table.columns)

        df = pd.DataFrame(table.rows, columns=column_names)
        return df

    except Exception as e:
        st.error(f"❌ Error executing KQL: {e}")

        # 🔁 Fallback query logic
        st.info("Trying fallback query (Heartbeat | take 5)...")
        try:
            fallback = logs_client.query_workspace(
                workspace_id=WORKSPACE_ID,
                query="Heartbeat | take 5",
                timespan=timedelta(days=1)
            )
            if fallback.tables:
                table = fallback.tables[0]
                try:
                    cols = [c.name for c in table.columns]
                except AttributeError:
                    cols = list(table.columns)
                df = pd.DataFrame(table.rows, columns=cols)
                st.success("✅ Fallback query worked using Heartbeat.")
                return df
        except Exception as e2:
            st.error(f"Fallback also failed: {e2}")
            return None


# =============================
# 📊 FUNCTION: Summarize Data
# =============================
def summarize_results(df):
    """Summarize tabular results using GPT."""
    try:
       
        
        summary_prompt = f"""
        Analyze this dataset and return the following:
        1. A short text summary (max 3 sentences)
        2. 3 KPIs in bullet format (Metric: Value)
        3. Summarize the following data as a table with columns:
        | Metric | Observation | Recommended Action |

        Data:
        {df.head(10).to_string(index=False)}
        """

        resp = openai_client.chat.completions.create(
            model=AZURE_OPENAI_DEPLOYMENT,
            messages=[
                {"role": "system", "content": "You are a data analyst who summarizes results clearly."},
                {"role": "user", "content": summary_prompt},
            ],
        )
        summary = resp.choices[0].message.content.strip()
        return summary
    except Exception as e:
        return f"Error summarizing results: {e}"


# =============================
# 🚀 MAIN APP LOGIC
# =============================
if st.button("Run Query") and query_text:
    kql_query = generate_kql(query_text)

    if kql_query:
        st.subheader("🧠 Generated KQL")
        st.code(kql_query, language="kql")

        df = run_kql(kql_query)

        if df is not None and not df.empty:
            st.dataframe(df.head(20))

            st.subheader("📋 Summary")
            summary = summarize_results(df)
            st.success(summary)
        else:
            st.warning("No data found. Try rephrasing your question.")