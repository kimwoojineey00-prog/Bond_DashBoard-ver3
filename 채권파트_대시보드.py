
from __future__ import annotations

import os
import re
import time
from html import unescape
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin
import xml.etree.ElementTree as ET

import pandas as pd
import requests
import streamlit as st
import urllib3
from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

try:
    import holidays
except ImportError:
    holidays = None

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

try:
    BASE_DIR = Path(__file__).resolve().parent
except NameError:
    BASE_DIR = Path.cwd()

TYPE_PERIOD_URL = (
    "https://freesis.kofia.or.kr/stat/FreeSIS.do"
    "?parentDivId=MSIS40100000000000&serviceId=STATFND0100100260"
)
DOWNLOAD_DIR = BASE_DIR / "kofia_download"
FLOW_DIR = BASE_DIR / "kofia_output"
SEIBRO_URL = (
    "https://seibro.or.kr/websquare/control.jsp"
    "?w2xPath=/IPORTAL/user/moneyMarke/BIP_CNTS04001V.xml&menuNo=123"
)
INFOMAX_BASE_URL = "https://news.einfomax.co.kr"
HANKYUNG_BOND_URL = "https://datacenter.hankyung.com/rates-bonds"
BOND_CO_KR_CP_URL = "https://www.bond.co.kr/conts/10076"
BOK_API_KEY = "A5L9E0C0QLZRA2LVQPRG"
SEIBRO_BASE_DATE_URL = "https://seibro.or.kr/IPORTAL/files/baseDate.xml"
SEIBRO_DANGI_CONTENTS_URL = "https://seibro.or.kr/IPORTAL/files/dangiContentsEL1.xml"
INFOMAX_RSS_URL = "https://news.einfomax.co.kr/rss/S1N16.xml"

NEWS_REPORTERS = ["손지현 기자", "피혜림 기자", "노현우 기자"]
FLOW_TARGET_COLUMNS = ["주식", "채권", "단기금융"]
SEIBRO_BUCKET_MAP = {
    "1": "1~10일",
    "2": "11~29일",
    "3": "30~89일",
    "4": "90~179일",
    "5": "180일~1년미만",
    "6": "1년이상",
}
SEIBRO_ROW_ORDER = ["CP", "ABCP", "단기사채", "CD", "합계"]
REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}

DOMESTIC_RATE_CODES = {
    "통안 91d": "010400000",
    "통안 1y": "010400001",
    "통안 2y": "010400002",
    "국채 3y": "010200000",
    "국고 5y": "010200001",
    "국고 10y": "010210000",
    "국고 20y": "010220000",
    "국고 30y": "010230000",
}

US_LABEL_ORDER = [
    "미국채 1y",
    "미국채 2y",
    "미국채 3y",
    "미국채 5y",
    "미국채 10y",
    "미국채 30y",
]

US_LABEL_MAP = {
    "미국 국채 1년": "미국채 1y",
    "미국 국채 2년": "미국채 2y",
    "미국 국채 3년": "미국채 3y",
    "미국 국채 5년": "미국채 5y",
    "미국 국채 10년": "미국채 10y",
    "미국 국채 30년": "미국채 30y",
}

TOP_DOMESTIC_RATE_LABELS = ["국채 3y", "국고 5y", "국고 10y", "국고 30y"]

DOWNLOAD_DIR.mkdir(exist_ok=True)
FLOW_DIR.mkdir(exist_ok=True)

st.set_page_config(
    page_title="채권/머니마켓펀드 시장 분석",
    page_icon="📊",
    layout="wide",
)


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def make_driver(headless: bool = True, download_dir: Path | None = None) -> webdriver.Chrome:
    options = Options()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--window-size=1920,1200")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument(
        "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
    chrome_binary_candidates = [
        os.environ.get("CHROME_BINARY"),
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/usr/bin/google-chrome",
    ]
    for candidate in chrome_binary_candidates:
        if candidate and Path(candidate).exists():
            options.binary_location = candidate
            break

    if download_dir is not None:
        prefs = {
            "download.default_directory": str(download_dir.resolve()),
            "download.prompt_for_download": False,
            "download.directory_upgrade": True,
            "safebrowsing.enabled": True,
        }
        options.add_experimental_option("prefs", prefs)

    chromedriver_candidates = [
        os.environ.get("CHROMEDRIVER_PATH"),
        "/usr/bin/chromedriver",
    ]
    driver_path = next(
        (candidate for candidate in chromedriver_candidates if candidate and Path(candidate).exists()),
        None,
    )
    service = Service(driver_path) if driver_path else Service(ChromeDriverManager().install())

    driver = webdriver.Chrome(
        service=service,
        options=options,
    )
    if download_dir is not None:
        try:
            driver.execute_cdp_cmd(
                "Page.setDownloadBehavior",
                {"behavior": "allow", "downloadPath": str(download_dir.resolve())},
            )
        except Exception:
            pass
    return driver


def get_previous_business_day(base_date: date | None = None) -> date:
    current = base_date or datetime.now().date()
    candidate = current - timedelta(days=1)

    kr_holidays = None
    if holidays is not None:
        kr_holidays = holidays.KR(years=[candidate.year, current.year])
        kr_holidays.update({date(candidate.year, 5, 1): "Labor Day"})

    while candidate.weekday() >= 5 or (kr_holidays and candidate in kr_holidays):
        candidate -= timedelta(days=1)

    return candidate


def split_sentences_korean(text: str) -> list[str]:
    text = normalize_text(text)
    if not text:
        return []

    sentences = re.split(r"(?<=[.!?])\s+", text)
    return [s.strip() for s in sentences if len(s.strip()) >= 20]


def parse_rate_string(rate_text: str) -> tuple[float | None, float | None]:
    current_match = re.search(r"([0-9.]+)%", rate_text)
    delta_match = re.search(r"\(([+-]?[0-9.]+)bp\)", rate_text)
    current = float(current_match.group(1)) if current_match else None
    delta = float(delta_match.group(1)) if delta_match else None
    return current, delta


def format_rate_value(value: float | None, delta_bp: float | None) -> str:
    if value is None:
        return "N/A"
    if delta_bp is None:
        return f"{value:.3f}%"
    return f"{value:.3f}% ({delta_bp:+.1f}bp)"


def build_rate_display_df(rate_df: pd.DataFrame) -> pd.DataFrame:
    if rate_df.empty:
        return rate_df

    out = rate_df.copy()
    out["금리"] = out.apply(
        lambda row: format_rate_value(row["수준(%)"], row["전일대비(bp)"]),
        axis=1,
    )
    return out[["구분", "지표", "금리"]]


def build_seibro_display_df(seibro_df: pd.DataFrame) -> pd.DataFrame:
    if seibro_df.empty:
        return seibro_df

    out = seibro_df.copy()
    numeric_cols = [
        col for col in out.columns[1:]
        if pd.api.types.is_numeric_dtype(out[col])
    ]
    for col in numeric_cols:
        out[col] = out[col].apply(
            lambda x: f"{x:,.0f}억원" if pd.notna(x) else ""
        )
    return out


def request_soup(url: str, *, params: dict | None = None, timeout: int = 20) -> BeautifulSoup:
    response = requests.get(
        url,
        params=params,
        timeout=timeout,
        headers=REQUEST_HEADERS,
    )
    response.raise_for_status()
    return BeautifulSoup(response.text, "html.parser")


def request_xml_root(url: str, *, params: dict | None = None, timeout: int = 20) -> ET.Element:
    response = requests.get(
        url,
        params=params,
        timeout=timeout,
        headers=REQUEST_HEADERS,
    )
    response.raise_for_status()
    return ET.fromstring(response.content)


def clear_download_folder(download_dir: Path = DOWNLOAD_DIR) -> None:
    for file_path in download_dir.glob("*"):
        if file_path.is_file():
            try:
                file_path.unlink()
            except OSError:
                pass


def wait_download_complete(download_dir: Path = DOWNLOAD_DIR, timeout: int = 90) -> Path:
    start = time.time()
    while time.time() - start < timeout:
        temp_files = list(download_dir.glob("*.crdownload"))
        excel_files = list(download_dir.glob("*.xlsx")) + list(download_dir.glob("*.xls"))
        if excel_files and not temp_files:
            return max(excel_files, key=lambda p: p.stat().st_mtime)
        time.sleep(1)
    raise TimeoutError("금융투자협회 엑셀 다운로드가 제한 시간 내 완료되지 않았습니다.")


def wait_freesis_loaded(driver: webdriver.Chrome, timeout: int = 40) -> None:
    WebDriverWait(driver, timeout).until(
        lambda d: d.execute_script(
            """
            if (!window.cpr || !cpr.core || !cpr.core.Platform) return false;
            var apps = cpr.core.Platform.INSTANCE.getAllRunningAppInstances();
            return apps.some(function(a) { return a.app && a.app.id === "AUM(펀드+투자일임)"; });
            """
        )
    )


def configure_type_period_query(
    driver: webdriver.Chrome,
    start_dt: datetime | None = None,
    end_dt: datetime | None = None,
) -> tuple[datetime, datetime]:
    script = """
    const startYmd = arguments[0];
    const endYmd = arguments[1];

    function allApps() {
      return cpr.core.Platform.INSTANCE.getAllRunningAppInstances();
    }

    function controls(app) {
      try {
        return app.getContainer().getAllRecursiveChildren();
      } catch (e) {
        return [];
      }
    }

    function textOf(app) {
      return controls(app).map(function(c) {
        return c.text || c.value || "";
      }).join(" ");
    }

    function appWithText(text) {
      return allApps().find(function(app) {
        return textOf(app).indexOf(text) >= 0;
      });
    }

    function lookupInText(titleText, controlId) {
      const app = appWithText(titleText);
      if (!app) throw new Error("FreeSIS control group not found: " + titleText);
      const control = app.lookup(controlId);
      if (!control) throw new Error("FreeSIS control not found: " + titleText + " / " + controlId);
      return control;
    }

    function setValue(titleText, controlId, value) {
      const control = lookupInText(titleText, controlId);
      const oldValue = control.value;
      if (control.putValue) control.putValue(value);
      else control.value = value;
      if (control.redraw) control.redraw();
      try {
        control.dispatchEvent(
          new cpr.events.CValueChangeEvent("value-change", {
            oldValue: oldValue,
            newValue: value
          })
        );
      } catch (e) {}
      return control.value;
    }

    setValue("조회기간", "cmbPeriod", "4");

    const periodApp = appWithText("조회기간");
    const dtiFrom = periodApp.lookup("dtiFrom");
    const dtiTo = periodApp.lookup("dtiTo");

    let finalEndYmd = endYmd || dtiTo.value;
    let finalStartYmd = startYmd;
    if (!finalStartYmd) {
      const y = Number(finalEndYmd.slice(0, 4));
      const m = Number(finalEndYmd.slice(4, 6)) - 1;
      const d = Number(finalEndYmd.slice(6, 8));
      const start = new Date(y, m, d);
      start.setFullYear(start.getFullYear() - 1);
      finalStartYmd =
        String(start.getFullYear()) +
        String(start.getMonth() + 1).padStart(2, "0") +
        String(start.getDate()).padStart(2, "0");
    }

    setValue("조회기간", "dtiFrom", finalStartYmd);
    setValue("조회기간", "dtiTo", finalEndYmd);
    setValue("설정원본", "rdb1", "1");
    setValue("일간/월간", "rdb1", "0");
    setValue("투자지역구분", "rdb1", "1");

    return {
      startYmd: finalStartYmd,
      endYmd: finalEndYmd
    };
    """

    start_ymd = start_dt.strftime("%Y%m%d") if start_dt else None
    end_ymd = end_dt.strftime("%Y%m%d") if end_dt else None
    result = driver.execute_script(script, start_ymd, end_ymd)
    return (
        datetime.strptime(result["startYmd"], "%Y%m%d"),
        datetime.strptime(result["endYmd"], "%Y%m%d"),
    )


def click_cpr_control(driver: webdriver.Chrome, app_id: str, control_id: str) -> None:
    rect = driver.execute_script(
        """
        const appId = arguments[0];
        const controlId = arguments[1];
        const app = cpr.core.Platform.INSTANCE
          .getAllRunningAppInstances()
          .find(function(a) { return a.app && a.app.id === appId; });
        if (!app) throw new Error("app not found: " + appId);
        const control = app.lookup(controlId);
        if (!control) throw new Error("control not found: " + appId + " / " + controlId);
        const rect = control.getActualRect();
        return {
          x: rect.left + rect.width / 2,
          y: rect.top + rect.height / 2
        };
        """,
        app_id,
        control_id,
    )
    x = int(rect["x"])
    y = int(rect["y"])
    ActionChains(driver).move_by_offset(x, y).click().move_by_offset(-x, -y).perform()


def click_query_button(driver: webdriver.Chrome) -> None:
    click_cpr_control(driver, "AUM(펀드+투자일임)", "btn1")
    time.sleep(18)


def click_excel_download(driver: webdriver.Chrome) -> None:
    click_cpr_control(driver, "udc/cmn/GridInfoButtons", "btnExcel")


def read_excel_loose(file_path: Path) -> pd.DataFrame:
    try:
        return pd.read_excel(file_path, header=None)
    except Exception as first_error:
        try:
            tables = pd.read_html(file_path)
            if tables:
                return tables[0]
        except Exception:
            pass
        raise RuntimeError(f"엑셀 파일을 읽지 못했습니다: {first_error}") from first_error


def clean_cell(value: object) -> str:
    if pd.isna(value):
        return ""
    return re.sub(r"\s+", "", str(value).strip())


def extract_stock_bond_shortmoney(file_path: Path) -> pd.DataFrame:
    raw = read_excel_loose(file_path)
    raw = raw.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)

    date_pattern = re.compile(r"\d{4}[/.-]\d{2}[/.-]\d{2}")
    data_start = None
    for i in range(len(raw)):
        row_text = " ".join(str(x) for x in raw.iloc[i].tolist())
        if date_pattern.search(row_text):
            data_start = i
            break

    if data_start is None:
        raise RuntimeError("엑셀에서 날짜 데이터 행을 찾지 못했습니다.")

    header_start = max(0, data_start - 5)
    header_block = raw.iloc[header_start:data_start].copy().ffill(axis=0).ffill(axis=1)
    data = raw.iloc[data_start:].copy().reset_index(drop=True)

    date_col = None
    for col_idx in range(raw.shape[1]):
        header_text = " ".join(clean_cell(v) for v in header_block.iloc[:, col_idx].tolist())
        sample_values = " ".join(str(v) for v in data.iloc[:5, col_idx].tolist())
        if "기준일자" in header_text or date_pattern.search(sample_values):
            date_col = col_idx
            break
    if date_col is None:
        date_col = 0

    selected_cols = {name: None for name in FLOW_TARGET_COLUMNS}
    for col_idx in range(raw.shape[1]):
        header_values = [clean_cell(v) for v in header_block.iloc[:, col_idx].tolist()]
        header_values = [v for v in header_values if v and v.lower() != "nan"]
        uniq: list[str] = []
        for value in header_values:
            if value not in uniq:
                uniq.append(value)
        if uniq:
            last_label = uniq[-1]
            if last_label in selected_cols and selected_cols[last_label] is None:
                selected_cols[last_label] = col_idx

    missing = [name for name, col_idx in selected_cols.items() if col_idx is None]
    if missing:
        raise RuntimeError(f"다음 컬럼을 찾지 못했습니다: {missing}")

    out = pd.DataFrame()
    out["기준일자"] = pd.to_datetime(data.iloc[:, date_col], errors="coerce")
    for name, col_idx in selected_cols.items():
        cleaned = (
            data.iloc[:, col_idx]
            .astype(str)
            .str.replace(",", "", regex=False)
            .str.replace("-", "", regex=False)
            .str.strip()
        )
        out[name] = pd.to_numeric(cleaned, errors="coerce")

    out = out.dropna(subset=["기준일자"]).sort_values("기준일자").reset_index(drop=True)
    return out


def download_kofia_type_period_excel(
    start_dt: datetime | None = None,
    end_dt: datetime | None = None,
) -> tuple[Path, datetime, datetime]:
    clear_download_folder(DOWNLOAD_DIR)
    driver = None
    try:
        driver = make_driver(headless=True, download_dir=DOWNLOAD_DIR)
        driver.get(TYPE_PERIOD_URL)
        wait_freesis_loaded(driver)
        actual_start, actual_end = configure_type_period_query(driver, start_dt, end_dt)
        click_query_button(driver)
        click_excel_download(driver)
        downloaded_file = wait_download_complete(DOWNLOAD_DIR, timeout=90)
        return downloaded_file, actual_start, actual_end
    finally:
        if driver is not None:
            driver.quit()


@st.cache_data(ttl=600, show_spinner=False)
def get_domestic_rates() -> tuple[pd.DataFrame, str]:
    today = datetime.now()
    start_date = (today - timedelta(days=35)).strftime("%Y%m%d")
    end_date = today.strftime("%Y%m%d")

    rows = []
    ref_date = ""

    for label, item_code in DOMESTIC_RATE_CODES.items():
        url = (
            f"https://ecos.bok.or.kr/api/StatisticSearch/{BOK_API_KEY}/json/kr"
            f"/1/100/817Y002/D/{start_date}/{end_date}/{item_code}"
        )
        response = requests.get(url, timeout=15, verify=False)
        response.raise_for_status()
        data = response.json()
        stats = data.get("StatisticSearch", {}).get("row", [])

        if len(stats) < 2:
            rows.append(
                {
                    "구분": "국내 주요 금리",
                    "지표": label,
                    "수준(%)": None,
                    "전일대비(bp)": None,
                }
            )
            continue

        curr = float(stats[-1]["DATA_VALUE"])
        prev = float(stats[-2]["DATA_VALUE"])
        delta_bp = round((curr - prev) * 100, 1)
        rows.append(
            {
                "구분": "국내 주요 금리",
                "지표": label,
                "수준(%)": curr,
                "전일대비(bp)": delta_bp,
            }
        )

        if not ref_date:
            t = stats[-1]["TIME"]
            ref_date = f"{t[:4]}-{t[4:6]}-{t[6:]}"

    return pd.DataFrame(rows), ref_date


@st.cache_data(ttl=1800, show_spinner=False)
def get_us_treasury_rates(headless: bool = True) -> pd.DataFrame:
    driver = make_driver(headless=headless)
    results: dict[str, str] = {}

    try:
        driver.get(HANKYUNG_BOND_URL)
        wait = WebDriverWait(driver, 20)
        overseas_tab = wait.until(
            EC.element_to_be_clickable(
                (
                    By.XPATH,
                    "//*[self::button or self::a or self::li][normalize-space(.)='해외']",
                )
            )
        )
        overseas_tab.click()
        time.sleep(2)

        for row in driver.find_elements(By.CSS_SELECTOR, "table tbody tr"):
            cols = row.find_elements(By.TAG_NAME, "td")
            if len(cols) < 4:
                continue

            name = normalize_text(cols[0].text)
            label = US_LABEL_MAP.get(name)
            if not label:
                continue

            close_text = cols[2].text.replace(",", "").strip()
            diff_text = cols[3].text.replace(",", "").strip()
            curr = float(close_text)
            diff = float(diff_text)
            results[label] = f"{curr:.3f}% ({diff:+.1f}bp)"
    finally:
        driver.quit()

    rows = []
    for label in US_LABEL_ORDER:
        current, delta = parse_rate_string(results.get(label, ""))
        rows.append(
            {
                "구분": "미국 주요 금리",
                "지표": label,
                "수준(%)": current,
                "전일대비(bp)": delta,
            }
        )

    return pd.DataFrame(rows)


@st.cache_data(ttl=1800, show_spinner=False)
def get_cp_matrix(headless: bool = True) -> pd.DataFrame:
    driver = make_driver(headless=headless)
    records: list[dict[str, str]] = []

    try:
        driver.get(BOND_CO_KR_CP_URL)
        wait = WebDriverWait(driver, 30)
        wait.until(EC.text_to_be_present_in_element((By.ID, "item02-table"), "A1"))
        time.sleep(2)

        for row in driver.find_elements(By.CSS_SELECTOR, "#item02-table tbody tr"):
            try:
                grade = row.find_element(By.CLASS_NAME, "divName").text.replace("CP ", "").strip()
                values = [
                    row.find_element(By.CLASS_NAME, f"value0{i}").text.strip()
                    for i in range(4, 10)
                ]
                records.append(
                    {
                        "등급": grade,
                        "1m": values[0],
                        "2m": values[1],
                        "3m": values[2],
                        "4m": values[3],
                        "6m": values[4],
                        "1y": values[5],
                    }
                )
            except Exception:
                continue
    finally:
        driver.quit()

    return pd.DataFrame(records)


@st.cache_data(ttl=1800, show_spinner=False)
def get_seibro_market_status(headless: bool = True) -> tuple[pd.DataFrame, str]:
    base_date_root = request_xml_root(SEIBRO_BASE_DATE_URL)
    data_root = request_xml_root(SEIBRO_DANGI_CONTENTS_URL)

    basis_node = base_date_root.find(".//bDate5")
    basis_raw = basis_node.attrib.get("value", "") if basis_node is not None else ""
    basis_date = (
        f"{basis_raw[:4]}/{basis_raw[4:6]}/{basis_raw[6:8]}"
        if len(basis_raw) == 8
        else ""
    )

    columns = ["구분", *SEIBRO_BUCKET_MAP.values(), "합계"]
    row_data = {
        row_name: {column: 0.0 for column in columns[1:-1]}
        for row_name in SEIBRO_ROW_ORDER[:-1]
    }

    for node in data_root.findall(".//R001/vector/data"):
        result = node.find("result")
        if result is None:
            continue

        secn_node = result.find("SECN_KACD_TP_NM")
        ddd_node = result.find("DDD")
        face_amt_node = result.find("FACE_AMT_SUM")
        secn_name = secn_node.attrib.get("value", "").strip() if secn_node is not None else ""
        bucket_key = ddd_node.attrib.get("value", "").strip() if ddd_node is not None else ""
        amount_text = face_amt_node.attrib.get("value", "").strip() if face_amt_node is not None else ""

        if secn_name not in row_data or bucket_key not in SEIBRO_BUCKET_MAP:
            continue

        bucket_name = SEIBRO_BUCKET_MAP[bucket_key]
        row_data[secn_name][bucket_name] = pd.to_numeric(amount_text, errors="coerce")

    records: list[dict[str, float | str]] = []
    for row_name in SEIBRO_ROW_ORDER[:-1]:
        record: dict[str, float | str] = {"구분": row_name}
        row_sum = 0.0
        for bucket_name in SEIBRO_BUCKET_MAP.values():
            value = row_data[row_name][bucket_name]
            numeric_value = 0.0 if pd.isna(value) else float(value)
            record[bucket_name] = numeric_value
            row_sum += numeric_value
        record["합계"] = row_sum
        records.append(record)

    total_record: dict[str, float | str] = {"구분": "합계"}
    for bucket_name in SEIBRO_BUCKET_MAP.values():
        total_record[bucket_name] = sum(float(record[bucket_name]) for record in records)
    total_record["합계"] = sum(float(total_record[bucket_name]) for bucket_name in SEIBRO_BUCKET_MAP.values())
    records.append(total_record)

    df = pd.DataFrame(records, columns=columns)
    return df, basis_date


def get_article_content_by_requests(url: str) -> dict[str, str]:
    try:
        soup = request_soup(url, timeout=15)

        title_el = soup.select_one("h3.article-head-title")
        author_el = soup.select_one(".article_byline")
        content_el = soup.select_one("#article-view-content-div")

        title = normalize_text(title_el.get_text(" ")) if title_el else ""
        author = normalize_text(author_el.get_text(" ")) if author_el else ""
        content = normalize_text(content_el.get_text(" ")) if content_el else ""

        return {"title": title, "author": author, "content": content}
    except Exception:
        return {"title": "", "author": "", "content": ""}


@st.cache_data(ttl=1800, show_spinner=False)
def get_bond_news(headless: bool = True) -> tuple[list[dict[str, str]], str]:
    def collect_articles_with_selenium(target_date_str: str) -> list[dict[str, str]]:
        driver = make_driver(headless=headless)
        wait = WebDriverWait(driver, 20)
        collected: list[dict[str, str]] = []

        try:
            for reporter in NEWS_REPORTERS:
                driver.get(INFOMAX_BASE_URL)
                time.sleep(5)

                try:
                    search_input = wait.until(EC.element_to_be_clickable((By.NAME, "sc_word")))
                    search_input.clear()

                    for char in reporter:
                        search_input.send_keys(char)
                        time.sleep(0.2)

                    search_input.send_keys(Keys.ENTER)
                    time.sleep(8)

                    items = driver.find_elements(By.CSS_SELECTOR, "ul.type1 > li, ul.type2 > li, .list-block")
                    for item in items:
                        full_text = normalize_text(item.text)
                        if target_date_str not in full_text or reporter not in full_text:
                            continue

                        title = ""
                        link = ""
                        for tag in item.find_elements(By.TAG_NAME, "a"):
                            tag_text = normalize_text(
                                tag.text
                                or tag.get_attribute("innerText")
                                or tag.get_attribute("textContent")
                                or ""
                            )
                            href = tag.get_attribute("href")
                            if len(tag_text) >= 5 and href:
                                title = tag_text
                                link = href
                                break

                        if not title or not link:
                            continue
                        if any(existing["link"] == link for existing in collected):
                            continue

                        collected.append(
                            {
                                "title": title,
                                "link": link,
                                "author": reporter,
                            }
                        )
                except Exception:
                    continue
        finally:
            driver.quit()

        return collected[:8]

    def collect_articles_with_rss(target_date_str: str) -> list[dict[str, str]]:
        rss_root = request_xml_root(INFOMAX_RSS_URL)
        collected: list[dict[str, str]] = []
        target_rss_date = target_date_str.replace(".", "-")

        for item in rss_root.findall(".//item"):
            title = normalize_text(unescape(item.findtext("title", default="")))
            link = normalize_text(item.findtext("link", default=""))
            author = normalize_text(item.findtext("author", default=""))
            pub_date = normalize_text(item.findtext("pubDate", default=""))

            if not title or not link or author not in NEWS_REPORTERS:
                continue
            if not pub_date.startswith(target_rss_date):
                continue

            collected.append(
                {
                    "title": title,
                    "link": link,
                    "author": author,
                }
            )

        return collected[:8]

    previous_business_day_str = get_previous_business_day().strftime("%Y.%m.%d")
    today_str = datetime.now().strftime("%Y.%m.%d")
    candidate_dates = [previous_business_day_str]
    if today_str != previous_business_day_str:
        candidate_dates.append(today_str)

    article_data: list[dict[str, str]] = []
    news_date = candidate_dates[0]

    for candidate_date_str in candidate_dates:
        article_data = collect_articles_with_selenium(candidate_date_str)
        if article_data:
            news_date = candidate_date_str
            break

    if not article_data:
        for candidate_date_str in candidate_dates:
            article_data = collect_articles_with_rss(candidate_date_str)
            if article_data:
                news_date = candidate_date_str
                break

    for article in article_data:
        fallback = get_article_content_by_requests(article["link"])
        content = fallback.get("content", "")
        article["content"] = content[:2500] if content else "본문 수집 실패"

    return article_data, news_date


def summarize_news(articles: list[dict[str, str]], target_date_str: str) -> str:
    if not articles:
        return "수집된 채권 뉴스가 없습니다."

    lines = [f"채권 뉴스 요약({target_date_str})", ""]
    for article in articles[:4]:
        lines.append(article["title"])
        lines.append("")
        sentences = split_sentences_korean(article.get("content", ""))[:3]
        if sentences:
            for sentence in sentences:
                lines.append(f"- {sentence}")
        else:
            lines.append("- 본문 요약 추출 실패")
        lines.append("")

    return "\n".join(lines)


@st.cache_data(ttl=600, show_spinner=False)
def load_latest_flow_data() -> tuple[pd.DataFrame, Path]:
    output_path = FLOW_DIR / f"kofia_유형별기간설정_주식_채권_단기금융_{datetime.now():%Y%m%d}.xlsx"

    try:
        downloaded_file, _, _ = download_kofia_type_period_excel()
        df = extract_stock_bond_shortmoney(downloaded_file)
        df.to_excel(output_path, index=False)
        return df, output_path
    except Exception as live_error:
        files = sorted(
            FLOW_DIR.glob("kofia_유형별기간설정_주식_채권_단기금융_*.xlsx"),
            key=lambda p: p.stat().st_mtime,
        )
        if not files:
            raise RuntimeError(
                "금융투자협회 수급 데이터를 내려받지 못했고, 사용할 로컬 백업 파일도 없습니다. "
                f"원인: {live_error}"
            ) from live_error

        latest_file = files[-1]
        df = pd.read_excel(latest_file)
        df["기준일자"] = pd.to_datetime(df["기준일자"], errors="coerce")
        df = df.dropna(subset=["기준일자"]).sort_values("기준일자").reset_index(drop=True)
        return df, latest_file


def render_top_domestic_rates(domestic_rate_df: pd.DataFrame, domestic_rate_date: str) -> None:
    st.subheader("국내 주요금리")

    display_map = domestic_rate_df.set_index("지표").to_dict("index")
    cols = st.columns(len(TOP_DOMESTIC_RATE_LABELS))

    for idx, label in enumerate(TOP_DOMESTIC_RATE_LABELS):
        row = display_map.get(label, {})
        value = format_rate_value(row.get("수준(%)"), row.get("전일대비(bp)"))
        cols[idx].metric(label, value)

    if domestic_rate_date:
        st.caption(f"기준일: {domestic_rate_date}")


st.title("채권/머니마켓펀드 시장 분석")

with st.sidebar:
    st.markdown("### 채권 전용 대시보드")
    st.caption("주요 금리, 단기시장, 수급 데이터를 한 화면에서 확인합니다.")
    st.divider()
    if st.button("새로고침", type="primary", use_container_width=True):
        st.cache_data.clear()
        st.rerun()

try:
    domestic_rate_df, domestic_rate_date = get_domestic_rates()
except Exception as exc:
    st.error(f"국내 금리 수집 실패: {exc}")
    st.stop()

try:
    us_rate_df = get_us_treasury_rates(headless=True)
except Exception as exc:
    us_rate_df = pd.DataFrame(columns=["구분", "지표", "수준(%)", "전일대비(bp)"])
    st.warning(f"미국 주요 금리 수집 실패: {exc}")

try:
    cp_df = get_cp_matrix(headless=True)
except Exception as exc:
    cp_df = pd.DataFrame()
    st.warning(f"CP 금리 Matrix 수집 실패: {exc}")

try:
    seibro_df, seibro_date = get_seibro_market_status(headless=True)
except Exception as exc:
    seibro_df = pd.DataFrame()
    seibro_date = ""
    st.warning(f"SEIBro 수집 실패: {exc}")

try:
    flow_df, latest_flow_file = load_latest_flow_data()
except Exception as exc:
    flow_df = pd.DataFrame()
    latest_flow_file = None
    flow_error_message = str(exc)
else:
    flow_error_message = ""

render_top_domestic_rates(domestic_rate_df, domestic_rate_date)

tab_news, tab_rates, tab_seibro, tab_flow = st.tabs(
    ["뉴스", "주요금리", "단기시장현황", "수급"]
)

with tab_news:
    st.subheader("인포맥스 채권 뉴스")
    try:
        articles, news_date = get_bond_news(headless=True)
        st.markdown(summarize_news(articles, news_date).replace("\n", "  \n"))
        st.divider()

        if not articles:
            st.warning("수집된 뉴스가 없습니다.")

        for idx, article in enumerate(articles, 1):
            with st.expander(f"{idx}. {article['title']}"):
                st.write(f"기자: {article['author']}")
                st.markdown(f"[원문 보기]({article['link']})")
                st.write(article.get("content", "")[:1200])
    except Exception as exc:
        st.warning(f"뉴스 수집 실패: {exc}")

with tab_rates:
    st.subheader("국내 주요 금리")
    st.dataframe(build_rate_display_df(domestic_rate_df), use_container_width=True, hide_index=True)

    st.subheader("미국 주요 금리")
    if us_rate_df.empty:
        st.info("미국 주요 금리 데이터가 없습니다.")
    else:
        st.dataframe(build_rate_display_df(us_rate_df), use_container_width=True, hide_index=True)

    st.subheader("CP 금리 Matrix")
    if cp_df.empty:
        st.info("CP 금리 Matrix 데이터가 없습니다.")
    else:
        st.dataframe(cp_df, use_container_width=True, hide_index=True)

with tab_seibro:
    st.subheader("SEIBro 단기시장 현황")
    if not seibro_df.empty:
        if seibro_date:
            st.caption(f"기준일: {seibro_date}")

        st.caption("단위: 억원")
        st.dataframe(build_seibro_display_df(seibro_df), use_container_width=True, hide_index=True)

        first_col = seibro_df.columns[0]
        numeric_cols = [
            col for col in seibro_df.columns[1:]
            if pd.api.types.is_numeric_dtype(seibro_df[col])
        ]
        chart_df = seibro_df[
            ~seibro_df[first_col].astype(str).str.contains("합계", na=False)
        ].set_index(first_col)[numeric_cols]

        if not chart_df.empty:
            st.markdown("#### 날짜별 잔존만기 현황")
            st.bar_chart(chart_df.T)
    else:
        st.info("SEIBro 데이터가 없습니다.")

with tab_flow:
    st.subheader("주식·채권·단기금융 수급 추이")
    if not flow_df.empty:
        chart_df = flow_df.set_index("기준일자")[["주식", "채권", "단기금융"]]
        st.line_chart(chart_df)

        latest_row = flow_df.iloc[-1].copy()
        latest_row["기준일자"] = latest_row["기준일자"].strftime("%Y-%m-%d")
        st.markdown("#### 최근 데이터")
        st.dataframe(pd.DataFrame([latest_row]), use_container_width=True, hide_index=True)

        st.markdown("#### 전체 데이터")
        st.dataframe(
            flow_df.sort_values("기준일자", ascending=False),
            use_container_width=True,
            hide_index=True,
        )

        if latest_flow_file is not None:
            with open(latest_flow_file, "rb") as file_obj:
                st.download_button(
                    "최신 수급 파일 다운로드",
                    data=file_obj.read(),
                    file_name=latest_flow_file.name,
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
    else:
        st.warning(flow_error_message or "수급 데이터가 없습니다.")




