import streamlit as st
import pandas as pd
import copy
import logging
from geopy.geocoders import Nominatim
from geopy.extra.rate_limiter import RateLimiter
import os
import tempfile
from typing import List, Optional, Tuple
import time
import folium
from folium.plugins import MarkerCluster
from streamlit_folium import folium_static
import json
import requests
import matplotlib.pyplot as plt
import altair as alt

# Configure basic logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
# Default map center (approximate center of the contiguous United States) and zoom
DEFAULT_MAP_CENTER = (39.8283, -98.5795)
DEFAULT_ZOOM = 4

# Function to read JSON data from a file
def read_json_data(file_path):
    attempts = 3
    backoff = 0.5
    for attempt in range(attempts):
        try:
            with open(file_path, 'r') as f:
                return json.load(f)
        except FileNotFoundError:
            logging.warning(f"Data file not found: {file_path}")
            return {}
        except json.JSONDecodeError as e:
            logging.warning(f"JSON decode error for {file_path}: {e}")
            return {}
        except (OSError, PermissionError) as e:
            logging.warning(f"I/O error reading {file_path} (attempt {attempt+1}): {e}")
            time.sleep(backoff * (attempt + 1))
            continue
        except Exception as e:
            logging.exception(f"Unexpected error reading {file_path}: {e}")
            return {}
    logging.error(f"Failed to read {file_path} after {attempts} attempts")
    return {}

# Function to process JSON data
def process_data(json_data):
    all_cases = []
    for category, cases in json_data.items():
        for case in cases:
            # avoid mutating incoming data
            case_copy = copy.deepcopy(case)
            case_copy['category'] = category
            all_cases.append(case_copy)
    
    df = pd.DataFrame(all_cases)
    expected_columns = ['case_number', 'location', 'dispatch', 'situation', 'open_status', 'stack_rank', 'category']
    missing = [col for col in expected_columns if col not in df.columns]
    if missing:
        logging.warning(f"Missing expected columns: {missing}")
        return None

    # Normalize and validate columns
    # Ensure case_number is string
    df['case_number'] = df['case_number'].astype(str)
    # Normalize priorities to the supported 0-10 scale where lower is higher priority.
    df['stack_rank'] = pd.to_numeric(df['stack_rank'], errors='coerce').fillna(10).clip(0, 10).astype(int)
    # Fill missing open_status with 'unknown'
    df['open_status'] = df.get('open_status').fillna('unknown')
    df = df.sort_values(by=['stack_rank', 'category', 'case_number']).reset_index(drop=True)
    return df

# Function to geocode locations
# Set up a rate-limited geocoder and cache individual lookups to avoid repeated requests
geolocator = Nominatim(user_agent="emergency_app")
_rate_limited_geocode = RateLimiter(geolocator.geocode, min_delay_seconds=1)

# Persistent cache file for geocoded coordinates keyed by case_number
GEOCODE_CACHE_PATH = "geocoded_cache.json"
FAILED_GEOCODE_RETRY_COOLDOWN_SECONDS = 5 * 60
LOW_CONFIDENCE_LOCATION_VALUES = {"abcd", "abcde", "test", "unknown", "n/a", "none", "null", "tbd", "sample"}


def build_geocode_response(query: str, reason: str, error_code: str, latitude=None, longitude=None) -> dict:
    return {
        "latitude": latitude,
        "longitude": longitude,
        "query": query,
        "reason": reason,
        "error_code": error_code,
    }


def validate_location_input(location: str) -> Optional[dict]:
    normalized = (location or "").strip().lower()
    if not normalized:
        return build_geocode_response(location, "Empty location", "EMPTY_LOCATION")

    if normalized in LOW_CONFIDENCE_LOCATION_VALUES:
        return build_geocode_response(location, "Location looks like placeholder text", "MATCH_REJECTED_LOW_CONFIDENCE")

    if "," not in normalized and " " not in normalized and normalized.isalpha() and len(normalized) < 5:
        return build_geocode_response(location, "Location is too short and vague to geocode safely", "MATCH_REJECTED_LOW_CONFIDENCE")

    return None


def build_geocode_candidates(location: str) -> List[str]:
    candidates: List[str] = []

    def add_candidate(candidate: str) -> None:
        normalized = candidate.strip()
        if normalized and normalized not in candidates:
            candidates.append(normalized)

    add_candidate(location)
    if location and not any(token in location.lower() for token in ["usa", "united states"]):
        add_candidate(f"{location}, USA")

    parts = [part.strip() for part in location.split(",") if part.strip()]
    minimum_remaining_parts = 1 if len(parts) == 2 else 2
    for index in range(1, len(parts)):
        broader_location = ", ".join(parts[index:])
        if len(parts[index:]) < minimum_remaining_parts:
            continue
        add_candidate(broader_location)
        if not any(token in broader_location.lower() for token in ["usa", "united states"]):
            add_candidate(f"{broader_location}, USA")

    return candidates


@st.cache_data(ttl=24 * 60 * 60)
def cached_geocode(location: str) -> dict:
    attempts = 2
    validation_error = validate_location_input(location)
    if validation_error:
        return validation_error

    candidate_locations = build_geocode_candidates(location)

    last_error = None
    last_error_code = "LOCATION_NOT_FOUND"
    for candidate in candidate_locations:
        for attempt in range(attempts):
            try:
                loc = _rate_limited_geocode(candidate, timeout=10)
                if loc:
                    reason = "Matched geocoder result"
                    error_code = "OK_EXACT_MATCH"
                    if candidate != location:
                        reason = "Matched fallback area from broader location query"
                        error_code = "OK_FALLBACK_MATCH"
                    return build_geocode_response(candidate, reason, error_code, loc.latitude, loc.longitude)
            except Exception as e:
                last_error = f"{type(e).__name__}: {e}"
                last_error_code = "GEOCODER_EXCEPTION"
                logging.warning(f"Geocode attempt {attempt+1} failed for '{candidate}': {e}")
                time.sleep(1)

    return build_geocode_response(
        candidate_locations[-1],
        last_error or "No match returned by geocoder",
        last_error_code,
    )


def load_geocode_cache() -> dict:
    if not os.path.exists(GEOCODE_CACHE_PATH):
        return {}
    attempts = 3
    backoff = 0.5
    for attempt in range(attempts):
        try:
            with open(GEOCODE_CACHE_PATH, "r") as f:
                return json.load(f)
        except json.JSONDecodeError as e:
            logging.warning(f"Geocode cache JSON decode error: {e}")
            return {}
        except (OSError, PermissionError) as e:
            logging.warning(f"I/O error loading geocode cache (attempt {attempt+1}): {e}")
            time.sleep(backoff * (attempt + 1))
            continue
        except Exception as e:
            logging.exception(f"Error loading geocode cache: {e}")
            return {}
    logging.error("Failed to load geocode cache after retries")
    return {}


def save_geocode_cache(cache: dict) -> None:
    # Write atomically to avoid corruption
    attempts = 3
    backoff = 0.5
    dir_name = os.path.dirname(GEOCODE_CACHE_PATH) or "."
    for attempt in range(attempts):
        try:
            fd, temp_path = tempfile.mkstemp(dir=dir_name)
            with os.fdopen(fd, "w") as tmp:
                json.dump(cache, tmp, indent=2)
            os.replace(temp_path, GEOCODE_CACHE_PATH)
            return
        except (OSError, PermissionError) as e:
            logging.warning(f"I/O error saving geocode cache (attempt {attempt+1}): {e}")
            time.sleep(backoff * (attempt + 1))
            continue
        except Exception:
            logging.exception("Failed to save geocode cache")
            return
    logging.error("Failed to save geocode cache after retries")


def clear_failed_geocode_entries(case_numbers: List[str]) -> None:
    cache = load_geocode_cache()
    updated = False
    for case_number in case_numbers:
        if case_number in cache:
            del cache[case_number]
            updated = True

    if updated:
        save_geocode_cache(cache)


def build_data_signature(json_data: dict) -> str:
    return json.dumps(json_data, sort_keys=True)


def build_map_data(df: pd.DataFrame) -> Tuple[pd.DataFrame, List[dict]]:
    coords, failures = get_coords_for_cases(df['case_number'].tolist(), df['location'].tolist())
    geocoded_df = df.copy()
    geocoded_df['latitude'] = [coord[0] for coord in coords]
    geocoded_df['longitude'] = [coord[1] for coord in coords]

    map_data = geocoded_df[['latitude', 'longitude', 'category', 'situation', 'case_number']].copy()
    map_data = map_data.dropna(subset=['latitude', 'longitude'])
    map_data['color'] = map_data['category'].apply(get_color)
    return map_data, failures



def get_coords_for_cases(case_numbers: List[str], locations: List[str]) -> Tuple[List[Tuple[float, float]], List[dict]]:
    """Return list of coords and failure details.

    Returns:
        (coords, failures)
    """
    cache = load_geocode_cache()
    coords: List[Tuple[float, float]] = []
    updated = False
    failures: List[dict] = []
    current_time = int(time.time())
    for case_no, loc in zip(case_numbers, locations):
        validation_error = validate_location_input(loc)
        if validation_error:
            coords.append((None, None))
            failures.append({
                "case_number": case_no,
                "location": loc,
                "query": validation_error.get("query"),
                "reason": validation_error.get("reason", "Unknown geocoding failure"),
                "error_code": validation_error.get("error_code", "UNKNOWN_GEOCODING_ERROR"),
                "retry_after_seconds": FAILED_GEOCODE_RETRY_COOLDOWN_SECONDS,
            })
            cache[case_no] = {
                "location": loc,
                "latitude": None,
                "longitude": None,
                "query": validation_error.get("query"),
                "reason": validation_error.get("reason", "Unknown geocoding failure"),
                "error_code": validation_error.get("error_code", "UNKNOWN_GEOCODING_ERROR"),
                "ts": current_time,
            }
            updated = True
            continue

        cached_entry = cache.get(case_no)
        if cached_entry:
            cached_location = cached_entry.get("location")
            entry = cache[case_no]
            cached_coords = (entry.get("latitude"), entry.get("longitude"))
            if cached_location == loc and cached_coords[0] is not None and cached_coords[1] is not None:
                coords.append(cached_coords)
                continue

            last_attempt_ts = int(entry.get("ts", 0) or 0)
            retry_after = last_attempt_ts + FAILED_GEOCODE_RETRY_COOLDOWN_SECONDS
            if (
                cached_location == loc
                and (cached_coords[0] is None or cached_coords[1] is None)
                and current_time < retry_after
            ):
                coords.append(cached_coords)
                failures.append({
                    "case_number": case_no,
                    "location": loc,
                    "query": entry.get("query", loc),
                    "reason": f"{entry.get('reason', 'Unknown geocoding failure')} (retry skipped until cooldown expires)",
                    "error_code": "RETRY_COOLDOWN_ACTIVE",
                    "retry_after_seconds": retry_after - current_time
                })
                continue

        # Refresh entries when the location changes or the cached coordinates are missing.
        geocode_result = cached_geocode(loc)
        latlon = (geocode_result.get("latitude"), geocode_result.get("longitude"))
        coords.append(latlon)
        if not latlon or latlon[0] is None or latlon[1] is None:
            failures.append({
                "case_number": case_no,
                "location": loc,
                "query": geocode_result.get("query"),
                "reason": geocode_result.get("reason", "Unknown geocoding failure"),
                "error_code": geocode_result.get("error_code", "UNKNOWN_GEOCODING_ERROR"),
                "retry_after_seconds": FAILED_GEOCODE_RETRY_COOLDOWN_SECONDS
            })
            cache[case_no] = {
                "location": loc,
                "latitude": None,
                "longitude": None,
                "query": geocode_result.get("query"),
                "reason": geocode_result.get("reason", "Unknown geocoding failure"),
                "error_code": geocode_result.get("error_code", "UNKNOWN_GEOCODING_ERROR"),
                "ts": int(time.time())
            }
            updated = True
        else:
            cache[case_no] = {
                "location": loc,
                "latitude": latlon[0],
                "longitude": latlon[1],
                "query": geocode_result.get("query"),
                "reason": geocode_result.get("reason", "Matched geocoder result"),
                "error_code": geocode_result.get("error_code", "OK_EXACT_MATCH"),
                "ts": int(time.time())
            }
            updated = True

    if updated:
        save_geocode_cache(cache)
    return coords, failures

# Central color map for charts and markers
COLOR_MAP = {
    "wildlife": "green",
    "police": "navy",
        "water": "cadetblue",
    "fire": "orange",
    "medical": "red"
}

# Color mapping for categories
def get_color(category):
    return COLOR_MAP.get(category, "gray")

# Function to send POST request
def send_post_request(data):
    url = "http://localhost:5000/webhook"
    headers = {"Content-Type": "application/json"}
    try:
        response = requests.post(url, data=json.dumps(data), headers=headers)
        if response.status_code == 200:
            st.success("POST request successful!")
        else:
            st.error(f"POST request failed with status code: {response.status_code}")
    except requests.exceptions.RequestException as e:
        st.error(f"An error occurred: {e}")

# Streamlit app
st.title("Emergency Call Insights")
st.caption("Dashboard data refreshes automatically every 5 seconds. Map updates only when you refresh it.")

# Path to the JSON file
json_file_path = "data.json"

# Initialize session state to store data
if 'data' not in st.session_state:
    st.session_state.data = {}
if 'latest_df' not in st.session_state:
    st.session_state.latest_df = None
if 'latest_data_signature' not in st.session_state:
    st.session_state.latest_data_signature = None
if 'map_data' not in st.session_state:
    st.session_state.map_data = pd.DataFrame()
if 'map_failures' not in st.session_state:
    st.session_state.map_failures = []
if 'map_last_refreshed_at' not in st.session_state:
    st.session_state.map_last_refreshed_at = None
if 'map_refreshed_signature' not in st.session_state:
    st.session_state.map_refreshed_signature = None
if 'map_center' not in st.session_state:
    st.session_state['map_center'] = DEFAULT_MAP_CENTER

@st.fragment(run_every="5s")
def render_dashboard_fragment() -> None:
    new_data = read_json_data(json_file_path)
    new_signature = build_data_signature(new_data)

    if new_data != st.session_state.data:
        st.session_state.data = new_data

    if new_signature != st.session_state.latest_data_signature:
        st.session_state.latest_data_signature = new_signature

    df = process_data(new_data)
    st.session_state.latest_df = df

    if df is None or df.empty:
        st.warning("No data available to display.")
        return

    st.subheader("Emergency Call Data")
    st.dataframe(df)

    col1, col2 = st.columns(2)

    with col1:
        st.subheader("Open Status Distribution")
        open_status_counts = df['open_status'].value_counts()

        fig, ax = plt.subplots()
        ax.pie(open_status_counts.values, labels=open_status_counts.index, autopct='%1.1f%%', startangle=90)
        ax.axis('equal')
        st.pyplot(fig)

    with col2:
        st.subheader("Task Priority by Category")
        chart = alt.Chart(df).mark_bar().encode(
            x='category:N',
            y='stack_rank:Q',
            color=alt.Color('category:N', scale=alt.Scale(domain=list(COLOR_MAP.keys()), range=list(COLOR_MAP.values()))),
            tooltip=['category', 'stack_rank', 'situation']
        ).properties(width=400, height=300)
        st.altair_chart(chart, use_container_width=True)

    category_counts = df['category'].value_counts().reset_index()
    category_counts.columns = ['category', 'count']
    st.subheader("Emergency Category Distribution")
    cat_chart = alt.Chart(category_counts).mark_bar().encode(
        x=alt.X('category:N', sort='-y'),
        y='count:Q',
        color=alt.Color('category:N', scale=alt.Scale(domain=list(COLOR_MAP.keys()), range=list(COLOR_MAP.values())))
    ).properties(width=400, height=200)
    st.altair_chart(cat_chart, use_container_width=True)


@st.fragment
def render_map_fragment() -> None:
    st.subheader("Locations on Map")

    latest_df = st.session_state.get('latest_df')
    refresh_requested = st.button("Refresh map", key="refresh_map")
    reset_position_requested = st.button("Reset Map Position", key="reset_map_position")

    if reset_position_requested:
        st.session_state['map_center'] = DEFAULT_MAP_CENTER

    map_is_stale = (
        st.session_state.get('map_refreshed_signature') is not None
        and st.session_state.get('map_refreshed_signature') != st.session_state.get('latest_data_signature')
    )
    if map_is_stale:
        st.info("Dashboard data changed. Press Refresh map to update locations.")

    failures = st.session_state.get('map_failures', [])
    retry_failed_requested = False

    if refresh_requested or retry_failed_requested:
        if retry_failed_requested:
            clear_failed_geocode_entries([failure['case_number'] for failure in failures])
            cached_geocode.clear()

        if latest_df is None or latest_df.empty:
            st.session_state.map_data = pd.DataFrame()
            st.session_state.map_failures = []
            st.session_state.map_last_refreshed_at = int(time.time())
            st.session_state.map_refreshed_signature = st.session_state.get('latest_data_signature')
        else:
            with st.spinner("Geocoding locations..."):
                map_data, failures = build_map_data(latest_df)
            st.session_state.map_data = map_data
            st.session_state.map_failures = failures
            st.session_state.map_last_refreshed_at = int(time.time())
            st.session_state.map_refreshed_signature = st.session_state.get('latest_data_signature')

    if st.session_state.get('map_last_refreshed_at'):
        refreshed_at = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st.session_state['map_last_refreshed_at']))
        st.caption(f"Map last refreshed at {refreshed_at}")

    map_data = st.session_state.get('map_data', pd.DataFrame())
    if map_data is None or map_data.empty:
        if latest_df is None or latest_df.empty:
            st.write("No valid locations to display on the map.")
        else:
            st.info("Press Refresh map to load or update map locations.")
        failures = st.session_state.get('map_failures', [])
        if failures:
            failure_df = pd.DataFrame(failures)
            preferred_columns = [
                'case_number',
                'location',
                'error_code',
                'reason',
                'query',
                'retry_after_seconds',
            ]
            visible_columns = [column for column in preferred_columns if column in failure_df.columns]
            st.warning(f"Geocoding failed for {len(failures)} location(s). Markers may be missing.")
            st.caption("Failure codes explain why a location could not be mapped or why a retry was skipped.")
            st.dataframe(failure_df[visible_columns], use_container_width=True, hide_index=True)
            with st.expander("Show geocoding failure details"):
                st.dataframe(failure_df[visible_columns], use_container_width=True, hide_index=True)
                if st.button("Retry failed geocodes", key="retry_failed_geocodes"):
                    clear_failed_geocode_entries([failure['case_number'] for failure in failures])
                    cached_geocode.clear()
                    st.rerun()
        return

    center = st.session_state.get('map_center', DEFAULT_MAP_CENTER)
    m = folium.Map(location=[center[0], center[1]], zoom_start=DEFAULT_ZOOM)
    marker_cluster = MarkerCluster().add_to(m)

    for _, row in map_data.iterrows():
        folium.Marker(
            location=(row['latitude'], row['longitude']),
            popup=f"Case: {row['case_number']}\nCategory: {row['category']}\nSituation: {row['situation']}",
            icon=folium.Icon(color=get_color(row['category']), icon='info-sign')
        ).add_to(marker_cluster)

    folium_static(m)

    failures = st.session_state.get('map_failures', [])
    if failures:
        failure_df = pd.DataFrame(failures)
        preferred_columns = [
            'case_number',
            'location',
            'error_code',
            'reason',
            'query',
            'retry_after_seconds',
        ]
        visible_columns = [column for column in preferred_columns if column in failure_df.columns]
        st.warning(f"Geocoding failed for {len(failures)} location(s). Markers may be missing.")
        st.caption("Failure codes explain why a location could not be mapped or why a retry was skipped.")
        # st.dataframe(failure_df[visible_columns], use_container_width=True, hide_index=True)
        with st.expander("Show geocoding failure details"):
            st.dataframe(failure_df[visible_columns], use_container_width=True, hide_index=True)
            if st.button("Retry failed geocodes", key="retry_failed_geocodes"):
                clear_failed_geocode_entries([failure['case_number'] for failure in failures])
                cached_geocode.clear()
                st.rerun()


render_dashboard_fragment()
render_map_fragment()
