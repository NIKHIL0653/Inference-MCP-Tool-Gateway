"""Lightweight Streamlit + Altair dashboard for live infer-mcp-gateway inspection."""

import altair as alt
import httpx
import pandas as pd
import streamlit as st

st.set_page_config(page_title="infer-mcp-gateway Dashboard", layout="wide")
st.title("infer-mcp-gateway — Live Inference & Observability")

with st.sidebar:
    st.header("Gateway Connection")
    gateway_url = st.text_input("Gateway Base URL", value="http://localhost:8000").rstrip("/")
    api_key = st.text_input("Bearer API Key", type="password", value="dev-local-key")
    max_tokens = st.slider("Max Output Tokens", min_value=32, max_value=1024, value=256, step=32)
    complexity = st.selectbox("Complexity Hint", options=["(auto)", "low", "medium", "high"])

headers = {"Authorization": f"Bearer {api_key}"}

if "history" not in st.session_state:
    st.session_state.history = []

col_left, col_right = st.columns([3, 2])

with col_right:
    st.subheader("Live Status")
    try:
        ready = httpx.get(f"{gateway_url}/readyz", timeout=5.0).json()
        summary = httpx.get(
            f"{gateway_url}/v1/metrics/summary", headers=headers, timeout=5.0
        ).json()
        c1, c2 = st.columns(2)
        c1.metric("Primary Backend", ready.get("primary_backend", "unknown"))
        c2.metric("Circuit State", ready.get("circuit_state", "unknown").upper())
        c3, c4 = st.columns(2)
        c3.metric("Requests", summary.get("request_count", 0))
        c4.metric("Errors", summary.get("error_count", 0))
        c5, c6 = st.columns(2)
        c5.metric("Avg Latency (ms)", summary.get("avg_latency_ms", 0.0))
        c6.metric("Est. Cost (USD)", f"${summary.get('total_cost_usd', 0.0):.6f}")
    except Exception as exc:
        st.warning(f"Gateway unreachable at {gateway_url}: {exc}")

with col_left:
    st.subheader("Send Inference Prompt")
    prompt = st.text_area("Prompt", value="Explain why prefix caching lowers TTFT in vLLM.")
    if st.button("Send Request", type="primary"):
        payload: dict[str, object] = {
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "stream": False,
        }
        if complexity != "(auto)":
            payload["complexity_hint"] = complexity

        try:
            resp = httpx.post(
                f"{gateway_url}/v1/chat/completions",
                json=payload,
                headers=headers,
                timeout=90.0,
            )
            if resp.status_code == 200:
                data = resp.json()
                st.success(
                    f"Backend: `{data['backend']}` | Model: `{data['model']}` | "
                    f"Latency: `{data['latency_ms']} ms` | Cost: `${data['estimated_cost_usd']}`"
                )
                st.write(data["content"])
                st.session_state.history.append(
                    {
                        "request": len(st.session_state.history) + 1,
                        "backend": data["backend"],
                        "latency_ms": data["latency_ms"],
                        "ttft_ms": data.get("ttft_ms") or data["latency_ms"],
                        "cost_usd": data["estimated_cost_usd"],
                    }
                )
            else:
                st.error(f"HTTP {resp.status_code}: {resp.text}")
        except Exception as exc:
            st.error(f"Request failed: {exc}")

if st.session_state.history:
    st.divider()
    st.subheader("Session Latency & TTFT")
    df = pd.DataFrame(st.session_state.history)
    chart = (
        alt.Chart(df)
        .mark_line(point=True)
        .encode(
            x=alt.X("request:O", title="Request #"),
            y=alt.Y("latency_ms:Q", title="Latency (ms)"),
            color=alt.Color("backend:N", title="Backend"),
            tooltip=["request", "backend", "latency_ms", "ttft_ms", "cost_usd"],
        )
        .properties(height=280)
    )
    st.altair_chart(chart, use_container_width=True)
