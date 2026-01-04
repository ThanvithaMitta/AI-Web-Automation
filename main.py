import os
import time
import ast
import xml.etree.ElementTree as ET
from typing import TypedDict, List, Optional

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import ElementNotInteractableException

from bs4 import BeautifulSoup
from docx import Document

from langgraph.graph import StateGraph, END
from groq import Groq

# =====================================================
# CONFIG
# =====================================================
MODEL = "llama-3.3-70b-versatile"
GROQ_API_KEY = os.getenv("GROQ_API_KEY")

if not GROQ_API_KEY:
    raise RuntimeError("❌ GROQ_API_KEY not set")

client = Groq(api_key=GROQ_API_KEY)
os.makedirs("evidence/screenshots", exist_ok=True)

# =====================================================
# STATE
# =====================================================
class AgentState(TypedDict):
    app_name: str
    url: str
    username: Optional[str]
    password: Optional[str]
    search_text: Optional[str]
    allow_llm_login: bool

    driver: Optional[webdriver.Chrome]

    reduced_home_html: Optional[str]
    reduced_login_html: Optional[str]
    reduced_search_html: Optional[str]

    llm_steps: Optional[List[str]]
    screenshots: List[str]
    error: Optional[str]

# =====================================================
# XML
# =====================================================
def load_apps():
    tree = ET.parse("config.xml")
    root = tree.getroot()

    apps = []
    for app in root.findall("application"):
        apps.append({
            "app_name": app.get("name"),
            "url": app.findtext("url"),
            "username": app.findtext("username"),
            "password": app.findtext("password"),
            "search_text": app.findtext("search"),
            "allow_llm_login": app.findtext("allow_llm_login") == "true",
        })
    return apps

# =====================================================
# SELENIUM
# =====================================================
def get_driver():
    options = webdriver.ChromeOptions()
    options.add_argument("--start-maximized")
    return webdriver.Chrome(options=options)

def wait_ready(driver, timeout=20):
    WebDriverWait(driver, timeout).until(
        lambda d: d.execute_script("return document.readyState") == "complete"
    )

def handle_cookies(driver):
    selectors = [
        "//button[contains(translate(text(),'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'accept')]",
        "//button[contains(@id,'onetrust')]",
    ]
    for xp in selectors:
        try:
            driver.find_element(By.XPATH, xp).click()
            time.sleep(1)
            print("🍪 Cookie popup closed")
            return
        except:
            pass

def safe_click(driver, by, value, timeout=15):
    handle_cookies(driver)

    try:
        el = WebDriverWait(driver, timeout).until(
            EC.presence_of_element_located((by, value))
        )

        driver.execute_script(
            "arguments[0].scrollIntoView({block:'center'});", el
        )

        WebDriverWait(driver, timeout).until(
            EC.element_to_be_clickable((by, value))
        )

        el.click()
        return True

    except Exception as e:
        print(f"⚠️ safe_click failed for ({by}, {value}) → {e}")
        return False



# =====================================================
# DOM REDUCTION
# =====================================================
def reduce_dom(html: str, keywords: List[str]) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "svg", "noscript"]):
        tag.decompose()

    blocks = []
    for tag in soup.find_all(["input", "button", "a", "form"]):
        text = " ".join([
            tag.get("id", ""),
            tag.get("name", ""),
            tag.get("placeholder", ""),
            tag.get("aria-label", ""),
            tag.get_text(strip=True),
        ]).lower()
        if any(k in text for k in keywords):
            blocks.append(str(tag))

    return "\n".join(blocks)

# =====================================================
# LLM
# =====================================================
def sanitize(code: str) -> List[str]:
    code = code.replace("```python", "").replace("```", "").strip()
    lines = []

    for line in code.splitlines():
        line = line.strip()
        if not line:
            continue

        # 🔥 CRITICAL FIX: unquote known variables
        line = line.replace('"USERNAME"', "USERNAME")
        line = line.replace("'USERNAME'", "USERNAME")
        line = line.replace('"PASSWORD"', "PASSWORD")
        line = line.replace("'PASSWORD'", "PASSWORD")
        line = line.replace('"SEARCH_TEXT"', "SEARCH_TEXT")
        line = line.replace("'SEARCH_TEXT'", "SEARCH_TEXT")

        # Validate syntax
        ast.parse(line)
        lines.append(line)

    return lines


def call_llm(prompt: str) -> List[str]:
    resp = client.chat.completions.create(
        model=MODEL,
        temperature=0,
        messages=[
            {
                "role": "system",
                "content": (
                    "Generate Selenium Python steps only.\n"
                    "- One action per line\n"
                    "- Use driver.find_element(By.X, ...)\n"
                    "- No navigation or imports\n"
                ),
            },
            {"role": "user", "content": prompt},
        ],
    )
    return sanitize(resp.choices[0].message.content)

def switch_to_login_iframe(driver):
    driver.switch_to.default_content()
    for iframe in driver.find_elements(By.TAG_NAME, "iframe"):
        try:
            driver.switch_to.frame(iframe)
            if driver.find_elements(By.XPATH, "//input[@type='password']"):
                print("🧩 Switched to login iframe")
                return True
            driver.switch_to.default_content()
        except:
            driver.switch_to.default_content()
    return False


# =====================================================
# EXECUTOR (FINAL, STABLE VERSION)
# =====================================================
def exec_llm_steps(state: AgentState):
    driver = state["driver"]

    # 1️⃣ HARD SAFETY: nothing to execute
    if not state.get("llm_steps"):
        print("⚠️ No LLM steps to execute, skipping node")
        return state

    # 2️⃣ HARD SAFETY: previous login nav failure
    if (
        state.get("error") == "LOGIN_NAV_FAILED"
        and state.get("allow_llm_login")
    ):
        print("⏭ Skipping steps — login navigation previously failed")
        return state

    locator_map = {
        "By.ID": By.ID,
        "By.NAME": By.NAME,
        "By.XPATH": By.XPATH,
        "By.CSS_SELECTOR": By.CSS_SELECTOR,
        "By.LINK_TEXT": By.LINK_TEXT,
        "By.PARTIAL_LINK_TEXT": By.PARTIAL_LINK_TEXT,
    }

    for i, step in enumerate(state["llm_steps"], 1):
        print("▶", step)

        # Ensure page is stable before every action
        time.sleep(1)
        handle_cookies(driver)

        # ---------------- CLICK ----------------
        if ".click()" in step:
            matched = False

            for by_text, by_value in locator_map.items():
                if by_text in step:
                    locator_value = (
                        step.split(by_text + ",")[1]
                        .split(")")[0]
                        .strip()
                        .strip("'\"")
                    )
                    
                    # 🚨 SPECIAL CASE: LOGIN SUBMIT → ENTER
                    if (
                        ".click()" in step
                        and "signon" in step.lower()
                    ):
                        print("🔐 Submitting login via ENTER instead of click")
                        try:
                            driver.find_element(By.XPATH, "//input[@type='password']").send_keys(Keys.ENTER)
                        except:
                            driver.switch_to.active_element.send_keys(Keys.ENTER)
                        matched = True
                        break
                    
                    success = safe_click(driver, by_value, locator_value)

                    if not success:
                        print(f"❌ Click failed: {step}")
                        state["error"] = "CLICK_FAILED"
                        return state  # ⛔ STOP GRAPH SAFELY

                    matched = True
                    break

            if not matched:
                raise RuntimeError(f"Unsupported locator in step: {step}")

        # ---------------- SEND_KEYS ----------------
        elif ".send_keys(" in step:
            
            # 🧩 ENSURE LOGIN IFRAME
            if any(k in step.lower() for k in ["username", "password", "email"]):
                switch_to_login_iframe(driver)
            
            # 🔐 SAFETY: skip search if SEARCH_TEXT missing
            if "SEARCH_TEXT" in step and not state.get("search_text"):
                print("⚠️ SEARCH_TEXT is None, skipping search step")
                continue

            # ✅ Auto-append ENTER only ONCE
            if (
                "SEARCH_TEXT" in step
                and "Keys.ENTER" not in step
            ):
                step = step.replace(
                    "send_keys(SEARCH_TEXT)",
                    "send_keys(SEARCH_TEXT, Keys.ENTER)"
                )

            # Extract locator
            locator_used = None
            locator_value = None

            for by_text, by_value in locator_map.items():
                if by_text in step:
                    locator_used = by_value
                    locator_value = (
                        step.split(by_text + ",")[1]
                        .split(")")[0]
                        .split(".send_keys")[0]
                        .strip()
                        .strip("'\"")
                    )
                    break

            # Wait ONLY if locator exists
            if locator_used and locator_value:
                try:
                    WebDriverWait(driver, 20).until(
                        EC.presence_of_element_located((locator_used, locator_value))
                    )
                    WebDriverWait(driver, 20).until(
                        EC.element_to_be_clickable((locator_used, locator_value))
                    )
                    
                    exec(step, {
                        "driver": driver,
                        "By": By,
                        "Keys": Keys,
                        "USERNAME": state["username"],
                        "PASSWORD": state["password"],
                        "SEARCH_TEXT": state["search_text"],
                    })
                except Exception:
                    # 🔥 OPEN TEXT FALLBACK (VERY IMPORTANT)
                    element = driver.find_element(locator_used, locator_value)
                    driver.execute_script(
                        "arguments[0].focus(); arguments[0].value = arguments[1];",
                        element,
                        state["username"] if "USERNAME" in step else state["password"],
                    )
        # ---------------- SCREENSHOT ----------------
        img = f"evidence/screenshots/{state['app_name']}_step_{i}.png"
        driver.save_screenshot(img)
        state["screenshots"].append(img)

    return state


# =====================================================
# NODES
# =====================================================

def open_home(state):
    driver = get_driver()
    driver.get(state["url"])
    wait_ready(driver)
    handle_cookies(driver)
    state["driver"] = driver
    return state

def extract_home(state):
    state["reduced_home_html"] = reduce_dom(
        state["driver"].page_source,
        ["login", "sign in", "account"]
    )
    open(f"evidence/{state['app_name']}_HOME.html", "w", encoding="utf-8").write(
        state["reduced_home_html"]
    )
    return state

def llm_login_nav(state):
    if not state["allow_llm_login"]:
        return state
    state["llm_steps"] = call_llm(
        f"Navigate to login.\nHTML:\n{state['reduced_home_html']}"
    )
    return state

def exec_login_nav(state: AgentState):
    driver = state["driver"]
    state["login_nav_success"] = False

    for step in state["llm_steps"]:
        print("▶", step)
        success = exec_llm_steps(driver, step, state)

        if success is False:
            print("❌ Login navigation failed, aborting login flow")
            state["error"] = "LOGIN_NAV_FAILED"
            state["llm_steps"] = None
            return state
        
    state["login_nav_success"] = True
    return state

def extract_login(state):
    state["reduced_login_html"] = reduce_dom(
        state["driver"].page_source,
        ["username", "email", "password"]
    )
    open(f"evidence/{state['app_name']}_LOGIN.html", "w", encoding="utf-8").write(
        state["reduced_login_html"]
    )
    return state

def llm_login_form(state):
    if not state["allow_llm_login"]:
        return state
    state["llm_steps"] = call_llm(
        f"Fill login using USERNAME and PASSWORD.\nHTML:\n{state['reduced_login_html']}"
    )
    return state

def extract_search(state: AgentState):
    driver = state["driver"]

    time.sleep(3)
    wait_ready(driver)

    if len(driver.window_handles) > 1:
        driver.switch_to.window(driver.window_handles[-1])

    handle_cookies(driver)

    # 🔥 CRITICAL WAIT
    try:
        WebDriverWait(driver, 20).until(
            EC.presence_of_element_located((
                By.XPATH,
                "//input[contains(@id,'search') or "
                "contains(@name,'search') or "
                "contains(@placeholder,'Search')]"
            ))
        )
        print("🔍 Search input detected")
    except:
        print("⚠️ Search input not detected, continuing anyway")

    reduced = reduce_dom(
        driver.page_source,
        ["search", "query", "find", "input"]
    )

    path = f"evidence/llm_input_{state['app_name']}_SEARCH.html"
    with open(path, "w", encoding="utf-8") as f:
        f.write(reduced)

    state["reduced_search_html"] = reduced
    return state

def llm_find_search_nav(state: AgentState):
    prompt = f"""
You are on a POST-LOGIN page.

Goal: navigate to the SEARCH page or open the search UI.

Rules:
- Click search icon, search link, or search menu
- Do NOT type yet
- Output 1–2 click steps only

HTML:
{state['reduced_home_html']}
"""
    state["llm_steps"] = call_llm(prompt)
    return state

def llm_search(state):
    prompt = f"""
    Perform SEARCH using SEARCH_TEXT.

    Rules:
    - Prefer ID or NAME attributes
    - If input has id='app-search', use it
    - Press ENTER after typing if no button

    HTML:
    {state['reduced_search_html']}
    """

    state["llm_steps"] = call_llm(prompt)
    return state

def report(state):
    doc = Document()
    doc.add_heading(state["app_name"], level=2)
    for img in state["screenshots"]:
        doc.add_picture(img)
    doc.save("evidence/Automation_Report.docx")
    state["driver"].quit()
    return state


# =====================================================
# GRAPH (CORRECT + CONDITIONAL)
# =====================================================
graph = StateGraph(AgentState)

graph.add_node("open_home", open_home)
graph.add_node("extract_home", extract_home)
graph.add_node("llm_login_nav", llm_login_nav)
graph.add_node("exec_login_nav", exec_llm_steps)
graph.add_node("extract_login", extract_login)
graph.add_node("llm_login_form", llm_login_form)
graph.add_node("exec_login_form", exec_llm_steps)
graph.add_node("extract_search", extract_search)
graph.add_node("llm_search", llm_search)
graph.add_node("exec_search", exec_llm_steps)
graph.add_node("report", report)

graph.set_entry_point("open_home")

graph.add_edge("open_home", "extract_home")
graph.add_edge("extract_home", "llm_login_nav")
graph.add_edge("llm_login_nav", "exec_login_nav")

graph.add_conditional_edges(
    "exec_login_nav",
    lambda s: "login" if s["allow_llm_login"] and s.get("llm_steps") else "search",
    {
        "login": "extract_login",
        "search": "extract_search",
    },
)

graph.add_edge("extract_login", "llm_login_form")
graph.add_edge("llm_login_form", "exec_login_form")

graph.add_conditional_edges(
    "exec_login_form",
    lambda s: "fail" if s.get("error") else "ok",
    {
        "fail": "report",
        "ok": "extract_search",
    },
)
graph.add_edge("extract_search", "llm_search")
graph.add_edge("llm_search", "exec_search")
graph.add_conditional_edges(
    "exec_search",
    lambda s: "fail" if s.get("error") else "ok",
    {
        "fail": "report",
        "ok": "report",
    },
)
graph.add_edge("report", END)
automation_graph = graph.compile()

#automation_graph.get_graph().print_ascii()
#automation_graph.get_graph().draw_png("automation_graph.png")

# =====================================================
# MAIN
# =====================================================
if __name__ == "__main__":
    for app in load_apps():
        state: AgentState = {
            **app,
            "driver": None,
            "reduced_home_html": None,
            "reduced_login_html": None,
            "reduced_search_html": None,
            "llm_steps": None,
            "screenshots": [],
            "error": None,
        }
        automation_graph.invoke(state)

    print("\n✅ FULL LANGGRAPH AUTOMATION COMPLETED")