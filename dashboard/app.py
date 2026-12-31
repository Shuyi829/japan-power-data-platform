"""Kyushu floor-price dashboard (Streamlit).

Every number comes from the semantic layer: the metrics.* tables that
`python -m jpower.metrics` materializes from the dbt saved queries (MetricFlow).
The only exception is the half-hourly scatter, which plots gold.mart_net_demand_floor
rows directly (individual points, not a metric).

Reads the Parquet snapshots in data/snapshots/ (refreshed at the end of every pipeline
run), never the pipeline's DuckDB file, so the dashboard can stay open while jobs run.

Run:  uv run streamlit run dashboard/app.py
"""

import altair as alt
import pandas as pd
import streamlit as st

from jpower.snapshots import DEFAULT_SNAPSHOT_DIR, open_snapshots

# Reference palette (validated): categorical slots 1-2, one-hue sequential blue ramp.
BLUE, ORANGE = "#257de0", "#f47230"
SEQ_BLUE = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
INK_2 = "#666666"
AREA_NAMES = {"KYS": "Kyushu"}

st.set_page_config(page_title="Japan power: floor prices", layout="wide")


@st.cache_data(ttl=300)
def query(sql: str) -> pd.DataFrame:
    """Query the Parquet snapshots (in-memory DuckDB): never locks the pipeline's database."""
    with open_snapshots(DEFAULT_SNAPSHOT_DIR) as con:
        return con.execute(sql).df()


def table_view(df: pd.DataFrame, label: str = "Show data") -> None:
    with st.expander(label):
        st.dataframe(df, hide_index=True, use_container_width=True)


def axis(title: str | None, fmt: str | None = None) -> alt.Axis:
    style = dict(grid=True, gridOpacity=0.4, labelColor=INK_2, titleColor=INK_2,
                 domain=False, ticks=False)  # fmt: skip
    return alt.Axis(title=title, **style, **({"format": fmt} if fmt else {}))


# --- data ------------------------------------------------------------------------------------

areas = query("select distinct area_code from metrics.floor_by_month order by 1")["area_code"]
st.title("When does Kyushu's power price hit the floor?")
area = st.selectbox(
    "Area", areas, format_func=lambda a: AREA_NAMES.get(a, a), label_visibility="collapsed"
)
name = AREA_NAMES.get(area, area)

fy = query(
    f"select * from metrics.floor_by_fiscal_year where area_code = '{area}' order by fiscal_year"
)
month = query(f"select * from metrics.floor_by_month where area_code = '{area}' order by month")
hour = query(f"select * from metrics.floor_by_hour where area_code = '{area}'")
span = query(f"""
    select min(period_start_jst) as first, max(period_start_jst) as last
    from gold.mart_net_demand_floor where area_code = '{area}'
""").iloc[0]

st.caption(
    f"{name}, {span['first']:%d %b %Y} to {span['last']:%d %b %Y %H:%M} JST, half-hourly. "
    "Japan's day-ahead price (JEPX) cannot go below 0.01 JPY/kWh, so a glut of solar "
    "shows up as floor-price periods instead of negative prices. "
    "Fiscal years run April to March."
)

# --- KPI row: latest full fiscal year ---------------------------------------------------------

full = fy[fy["half_hours"] >= 17520]  # full fiscal years only (365+ days)
latest = full.iloc[-1] if len(full) else fy.iloc[-1]
prev = full.iloc[-2] if len(full) > 1 else None


def delta(col: str, scale: float = 1.0, fmt: str = "{:+.1f}") -> str | None:
    return None if prev is None else fmt.format((latest[col] - prev[col]) * scale)


st.subheader(f"Fiscal year {int(latest['fiscal_year'])}")
k1, k2, k3, k4 = st.columns(4)
off_floor = f"vs {latest['avg_net_demand_off_floor_mw']:,.0f} MW above the floor"
k1.metric(
    "Half hours at the floor",
    f"{latest['floor_share']:.1%}",
    delta("floor_share", 100, "{:+.1f} pts"),
    delta_color="off",
)
k2.metric(
    f"Average {name} price (JPY/kWh)",
    f"{latest['avg_area_price']:.2f}",
    delta("avg_area_price", fmt="{:+.2f}"),
    delta_color="off",
)
k3.metric("Net demand at the floor", f"{latest['avg_net_demand_at_floor_mw']:,.0f} MW")
k3.caption(off_floor)
k4.metric(
    "Solar + wind share of demand",
    f"{latest['renewable_share']:.1%}",
    delta("renewable_share", 100, "{:+.1f} pts"),
    delta_color="off",
)
st.caption("Deltas compare with the previous full fiscal year.")

# --- 1. floor share by month ------------------------------------------------------------------

st.subheader("Floor periods peak in spring, with a smaller autumn peak")
bars = (
    alt.Chart(month)
    .mark_bar(color=BLUE, cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
    .encode(
        x=alt.X("yearmonth(month):T", axis=axis(None, "%b %Y"), title=None),
        y=alt.Y("floor_share:Q", axis=axis("Share of half hours at 0.01 JPY/kWh", "%")),
        tooltip=[
            alt.Tooltip("yearmonth(month):T", title="Month", format="%B %Y"),
            alt.Tooltip("floor_share:Q", title="At the floor", format=".1%"),
            alt.Tooltip("avg_area_price:Q", title=f"{name} price (JPY/kWh)", format=".2f"),
            alt.Tooltip("renewable_share:Q", title="Solar + wind share", format=".1%"),
        ],
    )
    .properties(height=280)
)
st.altair_chart(bars, use_container_width=True)
table_view(month[["month", "floor_share", "avg_area_price", "renewable_share", "half_hours"]])

# --- 2. area vs system price by month ---------------------------------------------------------

st.subheader(f"{name} trades below the national system price")
prices = month.melt(
    id_vars="month", value_vars=["avg_area_price", "avg_system_price"],
    var_name="series", value_name="price",
)  # fmt: skip
prices["series"] = prices["series"].map(
    {"avg_area_price": f"{name} area price", "avg_system_price": "System price"}
)
color = alt.Color(
    "series:N",
    scale=alt.Scale(domain=[f"{name} area price", "System price"], range=[BLUE, ORANGE]),
    legend=None,  # both lines are named at their ends
)
hover = alt.selection_point(fields=["month"], nearest=True, on="pointerover", empty=False)
base = alt.Chart(prices).encode(x=alt.X("yearmonth(month):T", axis=axis(None, "%b %Y")))
lines = base.mark_line(strokeWidth=2).encode(
    y=alt.Y("price:Q", axis=axis("Average price (JPY/kWh)")), color=color
)
rule = (
    base.mark_rule(color=INK_2, strokeWidth=1)
    .encode(
        opacity=alt.condition(hover, alt.value(0.6), alt.value(0)),
        tooltip=[
            alt.Tooltip("yearmonth(month):T", title="Month", format="%B %Y"),
            alt.Tooltip("price:Q", title="JPY/kWh", format=".2f"),
            alt.Tooltip("series:N", title="Series"),
        ],
    )
    .add_params(hover)
)
points = base.mark_point(size=80, filled=True).encode(
    y="price:Q", color=color, opacity=alt.condition(hover, alt.value(1), alt.value(0))
)
end_labels = (
    base.transform_window(
        rank="rank()", sort=[alt.SortField("month", order="descending")], groupby=["series"]
    )  # fmt: skip
    .transform_filter(alt.datum.rank == 1)
    .mark_text(align="left", dx=6, color=INK_2)
    .encode(y="price:Q", text="series:N")
)
st.altair_chart(
    (lines + rule + points + end_labels).properties(height=280), use_container_width=True
)
table_view(month[["month", "avg_area_price", "avg_system_price", "split_share"]])

# --- 3. hour of day x fiscal year heatmap -------------------------------------------------------

st.subheader("The floor is a midday problem")
heat = (
    alt.Chart(hour)
    .mark_rect(stroke="white", strokeWidth=2, cornerRadius=2)
    .encode(
        x=alt.X("hour_of_day:O", axis=axis("Hour of day (JST, period start)")),
        y=alt.Y("fiscal_year:O", axis=axis("Fiscal year")),
        color=alt.Color(
            "floor_share:Q",
            scale=alt.Scale(range=SEQ_BLUE, domain=[0, max(0.01, hour["floor_share"].max())]),
            legend=alt.Legend(
                title="At the floor", format="%", orient="top", labelColor=INK_2, titleColor=INK_2
            ),
        ),  # fmt: skip
        tooltip=[
            alt.Tooltip("fiscal_year:O", title="Fiscal year"),
            alt.Tooltip("hour_of_day:O", title="Hour (JST)"),
            alt.Tooltip("floor_share:Q", title="At the floor", format=".1%"),
            alt.Tooltip("avg_area_price:Q", title="Price (JPY/kWh)", format=".2f"),
            alt.Tooltip("avg_solar_mw:Q", title="Solar (MW)", format=",.0f"),
        ],
    )
    .properties(height=alt.Step(34))  # one fixed-height row per fiscal year
)
st.altair_chart(heat, use_container_width=True)
st.caption("FY2023 starts in October 2023 (the earliest month Kyushu still publishes).")
table_view(hour.sort_values(["fiscal_year", "hour_of_day"]))

# --- 4. net demand vs price, half-hourly --------------------------------------------------------

st.subheader("Floor prices only happen when net demand is low")
points_df = query(f"""
    select period_start_jst, net_demand_mw, area_price_jpy_kwh, is_floor
    from gold.mart_net_demand_floor
    where area_code = '{area}' and area_price_jpy_kwh is not null
      and period_start_jst >= (select max(period_start_jst) from gold.mart_net_demand_floor)
                              - interval 365 day
""")
points_df["price_level"] = points_df["is_floor"].map({True: "At the floor", False: "Above"})
scatter = (
    alt.Chart(points_df)
    .mark_circle(size=14, opacity=0.35)
    .encode(
        x=alt.X("net_demand_mw:Q", axis=axis("Net demand = demand - solar - wind (MW)", ",.0f")),
        y=alt.Y("area_price_jpy_kwh:Q", axis=axis(f"{name} price (JPY/kWh)")),
        color=alt.Color(
            "price_level:N",
            scale=alt.Scale(domain=["Above", "At the floor"], range=[BLUE, ORANGE]),
            legend=alt.Legend(title=None, orient="top", labelColor=INK_2),
        ),
        tooltip=[
            alt.Tooltip("period_start_jst:T", title="Half hour (JST)", format="%d %b %Y %H:%M"),
            alt.Tooltip("net_demand_mw:Q", title="Net demand (MW)", format=",.0f"),
            alt.Tooltip("area_price_jpy_kwh:Q", title="Price (JPY/kWh)", format=".2f"),
        ],
    )
    .properties(height=360)
)
st.altair_chart(scatter, use_container_width=True)
st.caption(f"Last 365 days, {len(points_df):,} half hours.")

# --- definitions -------------------------------------------------------------------------------

with st.expander("Definitions and sources"):
    st.markdown(
        """
- **Net demand**: area demand minus solar and wind generation (average MW per half hour).
- **At the floor**: area price at 0.01 JPY/kWh, the JEPX day-ahead minimum.
- **Split from the system price**: the area price differs from the national system price
  because interconnectors are full.
- Metrics are defined once in the dbt semantic layer (MetricFlow,
  `dbt/jpower/models/semantic/_semantic.yml`).
- Sources (public): Kyushu Electric Power Transmission & Distribution area supply-demand
  results; JEPX day-ahead spot results.
"""
    )
