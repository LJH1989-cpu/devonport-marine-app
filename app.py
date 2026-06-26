import streamlit as st
import requests
import datetime
import math
import plotly.graph_objects as go

LAT = -36.8288
LON = 174.8105
FORECAST_DAYS = 5
AUCKLAND_TZ = datetime.timezone(datetime.timedelta(hours=12))

st.set_page_config(page_title="Devonport Marine Window Optimizer", layout="centered")
st.title("⚓ Devonport Marine Window Optimizer")
st.write(f"Tracking conditions for coordinates: {LAT}, {LON}")

# ---------------------------------------------------------------------------
# API fetches
# ---------------------------------------------------------------------------
@st.cache_data(ttl=3600)
def get_weather():
    """Wind speed/direction, gusts, cloud cover, precipitation."""
    url = (
        f"https://api.open-meteo.com/v1/forecast"
        f"?latitude={LAT}&longitude={LON}"
        f"&hourly=wind_speed_10m,wind_direction_10m,wind_gusts_10m,cloud_cover,precipitation"
        f"&wind_speed_unit=kn"
        f"&timezone=Pacific%2FAuckland"
        f"&forecast_days={FORECAST_DAYS}"
    )
    r = requests.get(url, timeout=10)
    r.raise_for_status()
    return r.json()["hourly"]

@st.cache_data(ttl=3600)
def get_marine():
    """Wave height from Open-Meteo marine API."""
    url = (
        f"https://marine-api.open-meteo.com/v1/marine"
        f"?latitude={LAT}&longitude={LON}"
        f"&hourly=wave_height"
        f"&timezone=Pacific%2FAuckland"
        f"&forecast_days={FORECAST_DAYS}"
    )
    r = requests.get(url, timeout=10)
    r.raise_for_status()
    return r.json()["hourly"]

# ---------------------------------------------------------------------------
# Tide model — M2 + S2, calibrated for Auckland / Waitematā
# ---------------------------------------------------------------------------
def get_moon_phase_fraction():
    ref = datetime.datetime(2000, 1, 6, 18, 14, tzinfo=datetime.timezone.utc)
    now = datetime.datetime.now(datetime.timezone.utc)
    days = (now - ref).total_seconds() / 86400.0
    return (days % 29.530589) / 29.530589

def get_tide_heights_for_day(day_offset=0):
    moon_frac = get_moon_phase_fraction()
    total_moon_frac = ((moon_frac * 29.530589 + day_offset) % 29.530589) / 29.530589
    spring_factor = (math.cos(2 * math.pi * total_moon_frac) + 1) / 2
    MEAN = 2.00
    M2_AMP = 0.95 + spring_factor * 0.85
    S2_AMP = 0.20 + spring_factor * 0.25
    M2_PERIOD = 12.4206
    phase_off = 2 * math.pi * (total_moon_frac * 29.530589 % M2_PERIOD) / M2_PERIOD
    return [
        round(MEAN + M2_AMP * math.cos(2 * math.pi * h / M2_PERIOD - phase_off)
                   + S2_AMP * math.cos(2 * math.pi * h / 12.0 - phase_off), 2)
        for h in range(25)
    ]

def find_tide_extremes(heights):
    highs, lows = [], []
    for i in range(1, len(heights) - 1):
        if heights[i] > heights[i - 1] and heights[i] > heights[i + 1]:
            highs.append(i)
        elif heights[i] < heights[i - 1] and heights[i] < heights[i + 1]:
            lows.append(i)
    return highs, lows

# ---------------------------------------------------------------------------
# FISHING — scoring helpers
# ---------------------------------------------------------------------------
def wind_direction_label(deg):
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return dirs[round(deg / 45) % 8]

def shelter_bonus(wind_dir_deg):
    d = wind_dir_deg % 360
    if 180 <= d < 270:   return 15
    if 225 <= d < 315:   return 10
    if 270 <= d < 360:   return 5
    if 90  <= d < 180:   return 0
    if 0   <= d < 90:    return -15
    return 0

def weather_bonus(cloud_cover, precipitation):
    if precipitation >= 1.0:  return -25
    if precipitation >= 0.2:  return -10
    if cloud_cover <= 20:     return 15
    if cloud_cover <= 45:     return 8
    if cloud_cover <= 70:     return 0
    return -5

def weather_icon(cloud_cover, precipitation):
    if precipitation >= 1.0:  return "🌧️"
    if precipitation >= 0.2:  return "🌦️"
    if cloud_cover <= 20:     return "☀️"
    if cloud_cover <= 45:     return "⛅"
    if cloud_cover <= 70:     return "🌥️"
    return "☁️"

def weather_label(cloud_cover, precipitation):
    if precipitation >= 1.0:  return "Rain"
    if precipitation >= 0.2:  return "Showers"
    if cloud_cover <= 20:     return "Sunny"
    if cloud_cover <= 45:     return "Partly cloudy"
    if cloud_cover <= 70:     return "Mostly cloudy"
    return "Overcast"

def location_advice(wind_dir_deg, wind_speed):
    d = wind_dir_deg % 360
    if wind_speed > 18:
        return "Stay home or fish deep harbour — too rough for rocky outcrops."
    if 160 <= d < 290:
        return "Rough Rock & Torpedo Bay points ideal — land-sheltered, good snapper ground."
    if 290 <= d < 360 or 0 <= d < 45:
        return "Fish inside the harbour — try the Devonport wharf channel or inner Bay of Islands."
    if 45 <= d < 160:
        return "Work the western harbour wall — exposed side unfishable; stay sheltered."
    return "Assess on the water."

def calculate_score(wind_speed, wind_dir, hour, highs, cloud_cover=50, precipitation=0.0):
    score = 50
    if wind_speed < 7:    score += 25
    elif wind_speed > 15: score -= 20
    if hour in [6, 7, 16, 17, 18]: score += 20
    for hw in highs:
        diff = hw - hour
        if 0 < diff <= 2:  score += 20
        elif diff == 0:    score += 10
    score += shelter_bonus(wind_dir)
    score += weather_bonus(cloud_cover, precipitation)
    return max(0, min(100, score))

def score_emoji(s):
    if s > 75: return "🟢"
    if s > 50: return "🔵"
    return "⚪"

def score_word(s):
    if s > 75: return "Excellent"
    if s > 50: return "Good"
    return "Poor"

# ---------------------------------------------------------------------------
# SAILING — scoring helpers
# ---------------------------------------------------------------------------
def sail_safe(wind_speed, gusts):
    """Returns True if conditions are safe enough to sail."""
    return 4 <= wind_speed <= 22 and gusts <= 26

def sail_scores(wind_speed, wind_dir, hour, day_highs, day_lows, cloud_cover, precipitation):
    """
    Returns (devonport_score, narrowneck_score) out of 13 (10 base + 3 direction bonus).
    Caller must check sail_safe() first.
    """
    # Wind speed pts (0-4)
    if 8 <= wind_speed <= 16:
        wind_pts = 4
    elif (5 <= wind_speed <= 7) or (17 <= wind_speed <= 22):
        wind_pts = 2
    else:
        wind_pts = 0

    # Tide pts (0-3)
    tide_pts = 1.5  # default mid-tide
    for hw in day_highs:
        if abs(hw - hour) <= 2:   # within 2.5h of HW (integer hours)
            tide_pts = 3
            break
    else:
        for lw in day_lows:
            if abs(lw - hour) <= 1:   # at/near low water
                tide_pts = 0
                break

    # Sun/weather pts (0-3)
    if cloud_cover < 30 and precipitation < 0.2:
        sun_pts = 3
    elif cloud_cover <= 70 and precipitation < 0.2:
        sun_pts = 1.5
    else:
        sun_pts = 0

    base = wind_pts + tide_pts + sun_pts  # 0–10

    # Wind direction modifier (+3/-3 each location)
    d = wind_dir % 360
    easterly_northerly = d >= 337.5 or d < 157.5
    if easterly_northerly:
        dev_score = base - 3   # land shadow — turbulent
        nn_score  = base + 3   # onshore clean breeze
    else:
        dev_score = base + 3   # clean harbour breeze
        nn_score  = base - 3   # gusty offshore — dangerous

    return max(0.0, min(13.0, dev_score)), max(0.0, min(13.0, nn_score))

def sail_recommendation(dev_score, nn_score, wind_speed, gusts, wind_dir, cloud_cover, precipitation):
    """Returns a human-readable recommendation string."""
    if not sail_safe(wind_speed, gusts):
        if wind_speed < 4:
            return "🔴 **Do Not Sail** — wind too light (< 4 kts)"
        if wind_speed > 22 or gusts > 26:
            return "🔴 **Do Not Sail** — wind/gusts too strong (> 22/26 kts)"
    if dev_score > nn_score:
        margin = dev_score - nn_score
        tip = "Devonport Beach" if margin > 1 else "Devonport Beach (slight edge)"
        return f"⛵ **{tip}** — clean harbour breeze, sheltered water"
    elif nn_score > dev_score:
        margin = nn_score - dev_score
        tip = "Narrowneck Beach" if margin > 1 else "Narrowneck Beach (slight edge)"
        return f"⛵ **{tip}** — steady onshore breeze, open reach"
    else:
        return "⛵ **Either location** — conditions roughly equal"

def sail_score_label(score):
    if score >= 10: return "🟢 Excellent"
    if score >= 7:  return "🔵 Good"
    if score >= 4:  return "🟡 Fair"
    return "⚪ Poor"

# ---------------------------------------------------------------------------
# Moon phase label
# ---------------------------------------------------------------------------
def moon_label():
    p = get_moon_phase_fraction() * 100
    if p < 6 or p > 94:  return "🌑 New Moon (Springs)"
    elif p < 19:          return "🌒 Waxing Crescent"
    elif p < 31:          return "🌓 First Quarter (Neaps)"
    elif p < 44:          return "🌔 Waxing Gibbous"
    elif p < 56:          return "🌕 Full Moon (Springs)"
    elif p < 69:          return "🌖 Waning Gibbous"
    elif p < 81:          return "🌗 Last Quarter (Neaps)"
    else:                 return "🌘 Waning Crescent"

# ===========================================================================
# FETCH DATA
# ===========================================================================
fetch_ok = False
weather_data = None
marine_data  = None
fetch_error  = ""

try:
    weather_data = get_weather()
    marine_data  = get_marine()
    fetch_ok = True
except Exception as e:
    fetch_error = str(e)

current_hour    = datetime.datetime.now(AUCKLAND_TZ).hour
today_heights   = get_tide_heights_for_day(0)
today_highs, today_lows = find_tide_extremes(today_heights)

# ===========================================================================
# BUILD 72-HOUR WINDOW DATA
# ===========================================================================
window_data = []
if fetch_ok:
    n_hours = len(weather_data["wind_speed_10m"])
    for abs_hour in range(current_hour, current_hour + 72):
        day_off  = abs_hour // 24
        hour_idx = abs_hour % 24
        api_idx  = abs_hour

        if api_idx >= n_hours:
            break

        ws   = weather_data["wind_speed_10m"][api_idx]
        wd   = weather_data["wind_direction_10m"][api_idx]
        cc   = weather_data["cloud_cover"][api_idx]   if api_idx < len(weather_data["cloud_cover"])   else 50
        prec = weather_data["precipitation"][api_idx] if api_idx < len(weather_data["precipitation"]) else 0.0
        gust = weather_data["wind_gusts_10m"][api_idx] if api_idx < len(weather_data.get("wind_gusts_10m", [])) else ws * 1.3

        day_heights = get_tide_heights_for_day(day_off)
        day_highs_w, day_lows_w = find_tide_extremes(day_heights)

        score = calculate_score(ws, wd, hour_idx, day_highs_w, cc, prec)
        dt = (datetime.datetime.now(AUCKLAND_TZ)
              .replace(minute=0, second=0, microsecond=0)
              + datetime.timedelta(hours=(abs_hour - current_hour)))

        # Sailing scores for this hour
        if sail_safe(ws, gust) and 6 <= hour_idx <= 20:
            dev_s, nn_s = sail_scores(ws, wd, hour_idx, day_highs_w, day_lows_w, cc, prec)
        else:
            dev_s, nn_s = 0.0, 0.0

        window_data.append({
            "abs_hour":    abs_hour,
            "day_off":     day_off,
            "hour_idx":    hour_idx,
            "dt":          dt,
            "wind_speed":  ws,
            "wind_dir":    wd,
            "gusts":       gust,
            "cloud_cover": cc,
            "precipitation": prec,
            "score":       score,
            "location":    location_advice(wd, ws),
            "dev_sail":    dev_s,
            "nn_sail":     nn_s,
        })

# ===========================================================================
# SMART SUMMARY
# ===========================================================================
if fetch_ok and window_data:
    top_windows = sorted(window_data, key=lambda x: -x["score"])[:5]
    best = top_windows[0]
    best_dt_str = best["dt"].strftime("%A %d %b at %I:%M %p").replace(" 0", " ")
    best_wd_lbl = wind_direction_label(best["wind_dir"])
    best_wx     = weather_label(best["cloud_cover"], best["precipitation"])

    second = next((w for w in top_windows[1:] if abs(w["abs_hour"] - best["abs_hour"]) > 3), None)
    second_str = ""
    if second:
        second_str = f" A second good window opens {second['dt'].strftime('%A at %I:%M %p').replace(' 0', ' ')} (score {second['score']}/100)."

    summary = (
        f"**🎣 Your best window in the next 72 hours is {best_dt_str} "
        f"(score {best['score']}/100) — {best_wx}, {best['wind_speed']:.0f} kt {best_wd_lbl} winds.**"
        f"{second_str} "
        f"{best['location']}"
    )
    st.info(summary)
    fish_day_str = best["dt"].strftime("%A %d %b")
    st.markdown(
        f'<a href="#fishing-day-{best["day_off"]}" style="font-size:0.85em;">↓ Jump to {fish_day_str} in the fishing forecast</a>',
        unsafe_allow_html=True,
    )

    # Sailing summary tile
    sail_candidates = [w for w in window_data if (w["dev_sail"] > 0 or w["nn_sail"] > 0)]
    if sail_candidates:
        best_sail = max(sail_candidates, key=lambda x: max(x["dev_sail"], x["nn_sail"]))
        sail_dt_str = best_sail["dt"].strftime("%A %d %b at %I:%M %p").replace(" 0", " ")
        sail_ws     = best_sail["wind_speed"]
        sail_wd_lbl = wind_direction_label(best_sail["wind_dir"])
        sail_wx     = weather_label(best_sail["cloud_cover"], best_sail["precipitation"])
        sail_wx_ic  = weather_icon(best_sail["cloud_cover"], best_sail["precipitation"])
        if best_sail["dev_sail"] > best_sail["nn_sail"]:
            sail_bay   = "Devonport Beach"
            sail_score = best_sail["dev_sail"]
            sail_why   = "clean harbour breeze, sheltered water"
        elif best_sail["nn_sail"] > best_sail["dev_sail"]:
            sail_bay   = "Narrowneck Beach"
            sail_score = best_sail["nn_sail"]
            sail_why   = "steady onshore breeze, open reach"
        else:
            sail_bay   = "Either beach"
            sail_score = best_sail["dev_sail"]
            sail_why   = "conditions balanced"
        # Second distinct sailing window
        sail_second = next(
            (w for w in sail_candidates if abs(w["abs_hour"] - best_sail["abs_hour"]) > 3
             and max(w["dev_sail"], w["nn_sail"]) >= 5),
            None
        )
        sail_second_str = ""
        if sail_second:
            s2_bay = "Devonport" if sail_second["dev_sail"] >= sail_second["nn_sail"] else "Narrowneck"
            sail_second_str = (
                f" A second window opens {sail_second['dt'].strftime('%A at %I:%M %p').replace(' 0', ' ')}"
                f" at {s2_bay}."
            )
        sail_summary = (
            f"**⛵ Best sailing window: {sail_dt_str} at {sail_bay}**"
            f" (score {sail_score:.1f}/13) — {sail_wx_ic} {sail_wx}, {sail_ws:.0f} kt {sail_wd_lbl}."
            f"{sail_second_str} {sail_why.capitalize()}."
        )
        st.success(sail_summary)
        sail_day_off = best_sail.get("day_off", 0)
        sail_day_str = best_sail["dt"].strftime("%A %d %b")
        st.markdown(
            f'<a href="#sailing-day-{sail_day_off}" style="font-size:0.85em;">↓ Jump to {sail_day_str} in the sailing forecast</a>',
            unsafe_allow_html=True,
        )
    else:
        st.warning("⛵ No safe sailing windows in the next 72 hours (wind outside 4–22 kt range or gusts > 26 kt).")

elif not fetch_ok:
    st.error(f"Could not fetch marine data: {fetch_error}")

# ===========================================================================
# CURRENT CONDITIONS
# ===========================================================================
if fetch_ok:
    cw   = weather_data["wind_speed_10m"][current_hour]
    cwd  = weather_data["wind_direction_10m"][current_hour]
    cwv  = marine_data["wave_height"][current_hour]
    cc_now   = weather_data["cloud_cover"][current_hour]   if current_hour < len(weather_data["cloud_cover"])   else 50
    prec_now = weather_data["precipitation"][current_hour] if current_hour < len(weather_data["precipitation"]) else 0.0

    st.subheader("📊 Right Now Conditions")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Wind Speed",     f"{cw:.0f} knots")
    c2.metric("Wind Direction", f"{wind_direction_label(cwd)} ({cwd:.0f}°)")
    c3.metric("Wave Height",    f"{cwv:.2f} m")
    c4.metric("Sky",            f"{weather_icon(cc_now, prec_now)} {weather_label(cc_now, prec_now)}")

# ===========================================================================
# FISHING — 72-hour bite windows
# ===========================================================================
    st.subheader("🎣 Excellent Bite Windows — Next 72 Hours (6 am – 8 pm only)")

    daytime_excellent = [
        w for w in window_data[:72]
        if w["score"] >= 80 and 6 <= w["hour_idx"] <= 20
    ]

    def group_consecutive(windows):
        if not windows:
            return []
        groups, current = [], [windows[0]]
        for w in windows[1:]:
            if w["abs_hour"] == current[-1]["abs_hour"] + 1:
                current.append(w)
            else:
                groups.append(current)
                current = [w]
        groups.append(current)
        return groups

    runs = group_consecutive(daytime_excellent)

    if runs:
        for run in runs:
            best_in_run = max(run, key=lambda x: x["score"])
            start_dt    = run[0]["dt"]
            end_dt      = run[-1]["dt"]
            peak_dt     = best_in_run["dt"]
            day_str     = start_dt.strftime("%a %d %b")
            start_str   = start_dt.strftime("%I%p").lower().lstrip("0")
            end_str     = end_dt.strftime("%I%p").lower().lstrip("0")
            peak_str    = peak_dt.strftime("%I:%M%p").lower().lstrip("0")
            ws          = best_in_run["wind_speed"]
            dir_lbl     = wind_direction_label(best_in_run["wind_dir"])
            score       = best_in_run["score"]
            wx_icon     = weather_icon(best_in_run["cloud_cover"], best_in_run["precipitation"])
            wx_lbl      = weather_label(best_in_run["cloud_cover"], best_in_run["precipitation"])
            wx_b        = weather_bonus(best_in_run["cloud_cover"], best_in_run["precipitation"])

            if wx_b >= 8:
                wx_str = f"{wx_icon} {wx_lbl} — great fishing weather"
            elif wx_b >= 0:
                wx_str = f"{wx_icon} {wx_lbl}"
            else:
                wx_str = f"{wx_icon} {wx_lbl} *(weather reduces score)*"

            if len(run) == 1:
                window_label = f"{day_str} · {start_str}"
            else:
                window_label = f"{day_str} · {start_str}–{end_str}  _(peak: {peak_str})_"

            st.success(
                f"🟢 **{window_label}** — Score {score}/100  \n"
                f"{ws:.0f} kt {dir_lbl} · {wx_str}  \n"
                f"📍 {best_in_run['location']}"
            )
    else:
        st.info("No windows scoring 80+ between 6 am–8 pm in the next 72 hours. Check the 5-day forecast below.")

# ===========================================================================
# TIDE CHART
# ===========================================================================
st.divider()
st.subheader("🌊 Tide Prediction — Waitematā Harbour")
st.caption(f"{moon_label()} · M2+S2 harmonic model · Heights in metres above LAT")

hours_int = list(range(25))
labels    = [f"{h:02d}:00" for h in hours_int]

fig = go.Figure()
fig.add_trace(go.Scatter(
    x=hours_int, y=today_heights,
    mode="lines", fill="tozeroy",
    line=dict(color="#1a78c2", width=2),
    fillcolor="rgba(26,120,194,0.20)",
    hovertemplate="%{customdata} → %{y} m<extra></extra>",
    customdata=labels,
))

for h in today_highs:
    fig.add_trace(go.Scatter(
        x=[h], y=[today_heights[h]], mode="markers+text",
        marker=dict(color="#e05c00", size=10, symbol="triangle-up"),
        text=[f"HW {today_heights[h]:.2f}m"], textposition="top center",
        textfont=dict(size=11, color="#e05c00"), showlegend=False,
    ))
    rs = max(0, h - 2)
    fig.add_shape(type="rect", x0=rs, x1=h, y0=0, y1=max(today_heights) + 0.5,
        fillcolor="rgba(224,92,0,0.08)", line_width=0, layer="below")
    fig.add_annotation(x=rs + 0.5, y=max(today_heights) + 0.3,
        text="Run-in ★", showarrow=False, font=dict(size=10, color="#e05c00"))

for l in today_lows:
    fig.add_trace(go.Scatter(
        x=[l], y=[today_heights[l]], mode="markers+text",
        marker=dict(color="#555", size=10, symbol="triangle-down"),
        text=[f"LW {today_heights[l]:.2f}m"], textposition="bottom center",
        textfont=dict(size=11, color="#555"), showlegend=False,
    ))

fig.add_shape(type="line", x0=current_hour, x1=current_hour,
    y0=0, y1=max(today_heights) + 0.5,
    line=dict(color="red", width=1.5, dash="dash"))
fig.add_annotation(x=current_hour, y=max(today_heights) + 0.5,
    text="Now", showarrow=False, font=dict(color="red", size=11), yanchor="bottom")

fig.update_layout(
    height=320, margin=dict(t=20, b=40, l=40, r=20),
    xaxis=dict(tickmode="array", tickvals=hours_int[::2], ticktext=labels[::2],
               tickangle=-45, tickfont=dict(size=10), title="Time (local)"),
    yaxis=dict(title="Height (m)", range=[0, max(today_heights) + 0.7]),
    showlegend=False, plot_bgcolor="white",
)
fig.update_xaxes(showgrid=True, gridcolor="#ececec")
fig.update_yaxes(showgrid=True, gridcolor="#ececec")
st.plotly_chart(fig, use_container_width=True)

all_ex = sorted(
    [(h, today_heights[h], "⬆ High Water") for h in today_highs] +
    [(l, today_heights[l], "⬇ Low Water")  for l in today_lows]
)
if all_ex:
    st.markdown("**Today's tides at a glance:**")
    cols = st.columns(len(all_ex))
    for i, (hr, ht, lbl) in enumerate(all_ex):
        cols[i].metric(lbl, f"{ht:.2f} m", f"{hr:02d}:00")

# ===========================================================================
# 5-DAY FISHING FORECAST
# ===========================================================================
st.divider()
st.subheader("📅 5-Day Fishing Forecast")
st.caption("Best window score, peak bite hours, wind direction shelter rating, weather, and tide summary per day.")

today_date = datetime.date.today()

for day_off in range(FORECAST_DAYS):
    day_date    = today_date + datetime.timedelta(days=day_off)
    day_label   = day_date.strftime("%a %d %b") if day_off > 0 else f"Today ({day_date.strftime('%d %b')})"
    day_heights = get_tide_heights_for_day(day_off)
    day_highs_f, day_lows_f = find_tide_extremes(day_heights)

    start_idx = day_off * 24
    end_idx   = start_idx + 24

    if fetch_ok and end_idx <= len(weather_data["wind_speed_10m"]):
        day_winds = weather_data["wind_speed_10m"][start_idx:end_idx]
        day_dirs  = weather_data["wind_direction_10m"][start_idx:end_idx]
        day_cc    = (weather_data.get("cloud_cover", [])    or [])[start_idx:end_idx] or [50]*24
        day_prec  = (weather_data.get("precipitation", [])  or [])[start_idx:end_idx] or [0.0]*24
    else:
        day_winds = [10] * 24
        day_dirs  = [225] * 24
        day_cc    = [50] * 24
        day_prec  = [0.0] * 24

    while len(day_cc)   < 24: day_cc.append(50)
    while len(day_prec) < 24: day_prec.append(0.0)

    scores     = [calculate_score(day_winds[h], day_dirs[h], h, day_highs_f, day_cc[h], day_prec[h]) if 6 <= h <= 20 else 0 for h in range(24)]
    best_score = max(scores)
    best_hours = [h for h, s in enumerate(scores) if s == best_score and s > 0]
    best_label = ", ".join(f"{h:02d}:00" for h in best_hours[:3])
    avg_wd     = sum(day_dirs) / len(day_dirs)
    avg_ws     = sum(day_winds) / len(day_winds)

    day_cc_day   = day_cc[6:21]
    day_prec_day = day_prec[6:21]
    avg_cc   = sum(day_cc_day) / len(day_cc_day) if day_cc_day else 50
    max_prec = max(day_prec_day) if day_prec_day else 0.0
    wx_icon_day  = weather_icon(avg_cc, max_prec)
    wx_label_day = weather_label(avg_cc, max_prec)

    loc_tip = location_advice(avg_wd, avg_ws)
    hw_str  = ", ".join(f"{h:02d}:00 ({day_heights[h]:.1f}m)" for h in day_highs_f) or "—"
    lw_str  = ", ".join(f"{h:02d}:00 ({day_heights[h]:.1f}m)" for h in day_lows_f)  or "—"

    emoji = score_emoji(best_score)
    word  = score_word(best_score)

    st.markdown(f'<div id="fishing-day-{day_off}"></div>', unsafe_allow_html=True)
    with st.expander(f"{emoji} **{day_label}** — {word} ({best_score}/100)  {wx_icon_day}", expanded=(best_score > 50)):
        mc1, mc2, mc3, mc4 = st.columns(4)
        mc1.metric("Best Score",      f"{best_score}/100")
        mc2.metric("Peak Bite Hours", best_label)
        mc3.metric("Avg Wind",        f"{avg_ws:.0f} kt {wind_direction_label(avg_wd)}")
        mc4.metric("Weather",         f"{wx_icon_day} {wx_label_day}")

        st.markdown(f"📍 **Where to go:** {loc_tip}")
        st.markdown(f"🌊 **High Water:** {hw_str}")
        st.markdown(f"🔽 **Low Water:** {lw_str}")

        sp_heights = get_tide_heights_for_day(day_off)
        sp_fig = go.Figure(go.Scatter(
            x=list(range(25)), y=sp_heights, mode="lines", fill="tozeroy",
            line=dict(color="#1a78c2", width=1.5),
            fillcolor="rgba(26,120,194,0.15)",
        ))
        sp_fig.update_layout(
            height=120, margin=dict(t=5, b=25, l=30, r=10),
            xaxis=dict(tickmode="array", tickvals=[0, 6, 12, 18, 24],
                       ticktext=["00:00","06:00","12:00","18:00","24:00"],
                       tickfont=dict(size=9)),
            yaxis=dict(range=[0, max(sp_heights) + 0.5], tickfont=dict(size=9)),
            showlegend=False, plot_bgcolor="white",
        )
        sp_fig.update_xaxes(showgrid=True, gridcolor="#f0f0f0")
        sp_fig.update_yaxes(showgrid=True, gridcolor="#f0f0f0")
        st.plotly_chart(sp_fig, use_container_width=True)

# ===========================================================================
# 5-DAY SAILING FORECAST
# ===========================================================================
st.divider()
st.subheader("⛵ 5-Day Sailing Forecast")
st.caption(
    "Devonport Beach vs Narrowneck Beach (East Coast). "
    "Safety limits: wind 4–22 kts, gusts ≤ 26 kts. "
    "Scores out of 13 (10 base + 3 direction bonus)."
)

for day_off in range(FORECAST_DAYS):
    day_date    = today_date + datetime.timedelta(days=day_off)
    day_label   = day_date.strftime("%a %d %b") if day_off > 0 else f"Today ({day_date.strftime('%d %b')})"
    day_heights = get_tide_heights_for_day(day_off)
    day_highs_s, day_lows_s = find_tide_extremes(day_heights)

    start_idx = day_off * 24
    end_idx   = start_idx + 24

    if fetch_ok and end_idx <= len(weather_data["wind_speed_10m"]):
        day_winds  = weather_data["wind_speed_10m"][start_idx:end_idx]
        day_dirs   = weather_data["wind_direction_10m"][start_idx:end_idx]
        day_gusts  = (weather_data.get("wind_gusts_10m", []) or [])[start_idx:end_idx]
        day_cc     = (weather_data.get("cloud_cover", [])     or [])[start_idx:end_idx]
        day_prec   = (weather_data.get("precipitation", [])   or [])[start_idx:end_idx]
    else:
        day_winds  = [10] * 24
        day_dirs   = [225] * 24
        day_gusts  = [12] * 24
        day_cc     = [50] * 24
        day_prec   = [0.0] * 24

    while len(day_gusts) < 24: day_gusts.append(day_winds[len(day_gusts) - 1] * 1.3 if day_winds else 13)
    while len(day_cc)    < 24: day_cc.append(50)
    while len(day_prec)  < 24: day_prec.append(0.0)

    # Per-hour sailing analysis (daytime: 6am–8pm)
    sail_hours = []
    for h in range(6, 21):
        ws    = day_winds[h]
        wd    = day_dirs[h]
        gust  = day_gusts[h]
        cc    = day_cc[h]
        prec  = day_prec[h]
        safe  = sail_safe(ws, gust)
        if safe:
            dev_s, nn_s = sail_scores(ws, wd, h, day_highs_s, day_lows_s, cc, prec)
        else:
            dev_s, nn_s = 0.0, 0.0
        sail_hours.append({
            "hour": h,
            "wind_speed": ws,
            "wind_dir": wd,
            "gusts": gust,
            "cloud_cover": cc,
            "precipitation": prec,
            "safe": safe,
            "dev_score": dev_s,
            "nn_score": nn_s,
        })

    safe_hours   = [sh for sh in sail_hours if sh["safe"]]
    unsafe_hours = [sh for sh in sail_hours if not sh["safe"]]

    if safe_hours:
        best_dev_hour = max(safe_hours, key=lambda x: x["dev_score"])
        best_nn_hour  = max(safe_hours, key=lambda x: x["nn_score"])
        avg_dev = sum(sh["dev_score"] for sh in safe_hours) / len(safe_hours)
        avg_nn  = sum(sh["nn_score"]  for sh in safe_hours) / len(safe_hours)
        day_best_dev = round(max(sh["dev_score"] for sh in safe_hours), 1)
        day_best_nn  = round(max(sh["nn_score"]  for sh in safe_hours), 1)

        # Best contiguous sail windows (≥3 pts each location)
        def best_sail_window(hours_list, score_key, min_score=3):
            runs, cur = [], []
            for sh in hours_list:
                if sh[score_key] >= min_score:
                    cur.append(sh)
                else:
                    if cur: runs.append(cur)
                    cur = []
            if cur: runs.append(cur)
            if not runs: return None
            return max(runs, key=lambda r: sum(sh[score_key] for sh in r))

        dev_window = best_sail_window(safe_hours, "dev_score")
        nn_window  = best_sail_window(safe_hours, "nn_score")

        # Overall recommendation based on day averages
        if avg_dev > avg_nn + 0.5:
            rec_loc  = "🏖️ Devonport Beach"
            rec_note = "harbour breeze favours this side all day"
        elif avg_nn > avg_dev + 0.5:
            rec_loc  = "🏖️ Narrowneck Beach"
            rec_note = "onshore easterly gives clean conditions"
        else:
            rec_loc  = "🏖️ Either location"
            rec_note = "conditions roughly balanced today"

        # Overall day sailing quality
        overall_best = max(day_best_dev, day_best_nn)
        if overall_best >= 10:  sail_word, sail_em = "Excellent", "🟢"
        elif overall_best >= 7: sail_word, sail_em = "Good",      "🔵"
        elif overall_best >= 4: sail_word, sail_em = "Fair",      "🟡"
        else:                   sail_word, sail_em = "Poor",      "⚪"

        # Wind direction for day
        avg_wd_sail = sum(day_dirs[6:21]) / 15
        wx_icon_s   = weather_icon(sum(day_cc[6:21])/15, max(day_prec[6:21]))
    else:
        rec_loc = "🔴 Do Not Sail"
        rec_note = "wind conditions unsafe all day"
        sail_word, sail_em = "Unsafe", "🔴"
        dev_window = nn_window = None
        day_best_dev = day_best_nn = 0
        avg_wd_sail = sum(day_dirs[6:21]) / 15 if day_dirs else 0
        wx_icon_s = weather_icon(sum(day_cc[6:21])/15 if day_cc else 50, max(day_prec[6:21]) if day_prec else 0)

    avg_ws_sail = sum(day_winds[6:21]) / 15

    st.markdown(f'<div id="sailing-day-{day_off}"></div>', unsafe_allow_html=True)
    with st.expander(
        f"{sail_em} **{day_label}** — {sail_word}  ·  "
        f"{wind_direction_label(avg_wd_sail)} {avg_ws_sail:.0f} kt  {wx_icon_s}",
        expanded=(sail_word in ["Excellent", "Good"])
    ):
        # Top metrics row
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("🏖️ Devonport",  f"{day_best_dev:.1f}/13", help="Best hourly score (6am–8pm)")
        col2.metric("🏖️ Narrowneck", f"{day_best_nn:.1f}/13",  help="Best hourly score (6am–8pm)")
        col3.metric("Avg Wind",      f"{avg_ws_sail:.0f} kt {wind_direction_label(avg_wd_sail)}")
        col4.metric("Sky",           f"{wx_icon_s} {weather_label(sum(day_cc[6:21])/15, max(day_prec[6:21]))}")

        # Recommendation
        if safe_hours:
            st.markdown(f"**📍 Recommended:** {rec_loc} — {rec_note}")
        else:
            st.error("🔴 **Do Not Sail** — wind conditions are outside safe limits all day.")

        # Best windows
        if dev_window:
            dw_start = f"{dev_window[0]['hour']:02d}:00"
            dw_end   = f"{dev_window[-1]['hour']:02d}:00"
            dw_best  = max(dev_window, key=lambda x: x["dev_score"])
            st.markdown(
                f"⛵ **Devonport best window:** {dw_start}–{dw_end}  "
                f"({sail_score_label(dw_best['dev_score'])}, "
                f"{dw_best['wind_speed']:.0f} kt {wind_direction_label(dw_best['wind_dir'])})"
            )

        if nn_window:
            nw_start = f"{nn_window[0]['hour']:02d}:00"
            nw_end   = f"{nn_window[-1]['hour']:02d}:00"
            nw_best  = max(nn_window, key=lambda x: x["nn_score"])
            st.markdown(
                f"⛵ **Narrowneck best window:** {nw_start}–{nw_end}  "
                f"({sail_score_label(nw_best['nn_score'])}, "
                f"{nw_best['wind_speed']:.0f} kt {wind_direction_label(nw_best['wind_dir'])})"
            )

        # Unsafe hour warnings
        if unsafe_hours:
            unsafe_strs = []
            for sh in unsafe_hours:
                if sh["wind_speed"] < 4:
                    reason = f"too light ({sh['wind_speed']:.0f} kt)"
                elif sh["wind_speed"] > 22:
                    reason = f"too strong ({sh['wind_speed']:.0f} kt)"
                else:
                    reason = f"gusts {sh['gusts']:.0f} kt"
                unsafe_strs.append(f"{sh['hour']:02d}:00 ({reason})")
            if len(unsafe_strs) <= 4:
                st.caption(f"🔴 Unsafe hours: {', '.join(unsafe_strs)}")
            else:
                st.caption(f"🔴 {len(unsafe_hours)} hours unsafe between 6am–8pm.")

        # Hourly breakdown table
        if safe_hours:
            st.markdown("**Hourly breakdown (safe hours only):**")
            rows = []
            for sh in safe_hours:
                better = "🏖️ Dev" if sh["dev_score"] > sh["nn_score"] else ("🏖️ NN" if sh["nn_score"] > sh["dev_score"] else "Equal")
                rows.append(
                    f"| {sh['hour']:02d}:00 "
                    f"| {sh['wind_speed']:.0f} kt {wind_direction_label(sh['wind_dir'])} "
                    f"| {weather_icon(sh['cloud_cover'], sh['precipitation'])} "
                    f"| Dev: **{sh['dev_score']:.1f}** "
                    f"| NN: **{sh['nn_score']:.1f}** "
                    f"| {better} |"
                )
            table_md = "| Time | Wind | Sky | Devonport | Narrowneck | Better |\n|---|---|---|---|---|---|\n"
            table_md += "\n".join(rows)
            st.markdown(table_md)
