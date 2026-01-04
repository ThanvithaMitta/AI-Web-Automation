# 🤖 Generic LLM-Driven Web Automation Framework (LangGraph + Selenium)

This project is a **generic, AI-driven web automation framework** that uses:

* **Selenium** for browser automation
* **Groq LLaMA (llama-3.3-70b-versatile)** for intelligent UI reasoning
* **LangGraph** to orchestrate automation flows (login → search → report)
* **DOM reduction** to efficiently provide context to the LLM

---

## 📁 Project Structure

```
.
├── main.py                    # Core automation logic
├── config.xml                 # Application configuration (NOT committed)
├── evidence/
│   ├── screenshots/           # Screenshots after each step
│   └── llm_input_*.html       # Reduced DOM sent to LLM
├── README.md
└── .gitignore
```

## 🔐 Groq API Key Setup (Required)

This project uses **Groq's LLaMA models** to dynamically generate Selenium automation steps.

### 📌 Step 1: Get a Groq API Key

1. Visit 👉 [https://console.groq.com](https://console.groq.com)
2. Sign in / create an account
3. Generate an API key (It looks like: `gsk_********************`)

### 📌 Step 2: Set the API Key in Your Environment

#### 🪟 Windows (PowerShell)

Run **inside your virtual environment terminal**:

```powershell
$env:GROQ_API_KEY="gsk_.............."
```

> ⚠️ This sets the key **only for the current terminal session**.

#### 🐧 macOS / Linux

```bash
export GROQ_API_KEY="gsk_.............."
```

---

## 📄 config.xml (Required)

⚠️ **You must create `config.xml` manually.** It is **not included** in the repository for security reasons.

### 🔧 Structure of `config.xml`

```xml
<applications>
    <application>
        <name>OpenText</name>
        <url>https://www.opentext.com</url>
        <username>your_username</username>
        <password>your_password</password>
        <search>content server</search>
        <allow_llm_login>true</allow_llm_login>
    </application>
    
    <application>
        <name>YouTube</name>
        <url>https://www.youtube.com</url>
        <username></username>
        <password></password>
        <search>AI automation</search>
        <allow_llm_login>false</allow_llm_login>
    </application>
</applications>
```

---

## 🔁 Execution Flow (LangGraph)

1. Open Home Page
2. Extract & Reduce Home DOM
3. LLM decides how to reach Login
4. Execute Login Navigation
5. Extract Login DOM
6. LLM fills Login Form
7. Extract Search DOM
8. LLM performs Search
9. Capture Screenshots
10. Generate Report

All transitions are **controlled by conditional edges**.

---

## ▶️ Running the Project

```bash
python main.py
```

---

## 📸 Screenshots & Evidence

* Screenshots are captured **after every LLM step**
* Saved under:

```
evidence/screenshots/
```

* Reduced DOMs sent to the LLM are saved as:

```
evidence/llm_input_<step>_<timestamp>.html
```

