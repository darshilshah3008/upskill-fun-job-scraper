import csv
import sys
import time
import re
from pathlib import Path
from urllib.parse import urljoin
from typing import List, Tuple, Dict, Any

# Attempt to import Playwright, or exit if missing
try:
    from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError
except ImportError:
    print("❌ Error: 'playwright' library is not installed.")
    print("Please run: pip install playwright && playwright install")
    sys.exit(1)

# ==============================================================================
# 1. CONFIGURATION
# ==============================================================================

# CRITICAL: This now points to the new file you uploaded.
INPUT_COMPANY_FILE = "Top100_H1B_Sponsor_Companies_with_Career_Links1.csv"
OUTPUT_JOBS_FILE = "embedded_jobs_us_final_v7_optimized.csv"

# ==============================================================================
# 2. RESUME MATCHING (Based on your Profile)
# ==============================================================================

# Highly specific keywords from your Resume (Automotive, RTOS, Diagnostics)
RESUME_KEYWORDS = [
    # Protocols (Crucial for Automotive/Agricultural)
    "j1939", "isobus", "can bus", "can-bus", "uds", "kwp2000", "ethernet", "ble", 
    "spi", "i2c", "uart", "can",
    
    # RTOS & Core Tech
    "rtos", "freertos", "embedded linux", "custom rtos", "bare metal", "firmware", 
    "embedded c", "microcontroller", "mcu", "bsp", "bootloader", "device driver", 
    "ota", "over the air", "iot",
    
    # Hardware & Tools
    "stm32", "ti tiva", "apollo3", "nxp", "renesas", "raspberry pi",
    "canalyzer", "wireshark", "gitlab", "jenkins", "docker", "svn",
    "simulink", "matlab",
    
    # Domain & Concepts
    "automotive", "agricultural", "industrial iot", "sprayers", "axle control", 
    "suspension", "motor control", "diagnostics", "iso 25119", "pcb bring-up", 
    "validation", "failure analysis", "cross-functional debugging"
]

# Keywords that MUST be in the link text to confirm it's a job/role
VALID_JOB_TITLES = [
    "engineer", "developer", "architect", "lead", "senior", "principal", "staff", 
    "specialist", "technician", "consultant", "firmware", "embedded", "driver", 
    "integrator", "verification", "validation", "tester", "programmer"
]

# Core embedded terms used for the most basic filter check
CORE_EMBEDDED_TERMS = ["embedded", "firmware", "rtos", "j1939", "can", "microcontroller", "device driver"]

# URLs that are definitely NOT job postings
URL_BLOCKLIST = [
    "/investors", "/investor", "/media", "/news", "/press", "/products", 
    "/services", "/solutions", "/about-us", "/our-story", "/contact", 
    "/login", "/signin", "/legal", "/privacy", "/terms", "/blog", "/events",
]

# ==============================================================================
# 3. URL AUTO-CORRECTION (CRITICAL FIXES FOR FAILING SITES)
# ==============================================================================

URL_OVERRIDES = {
    # CRITICAL FIXES - Target specific search pages for better results
    # *** NEW GOOGLE SITE SEARCH OVERRIDES FOR HARD-TO-SCRAPE SITES ***
    "google": "https://www.google.com/search?q=site%3Acareers.google.com+%22embedded+software+engineer%22+OR+%22firmware+engineer%22+usa",
    "microsoft": "https://www.google.com/search?q=site%3Ajobs.careers.microsoft.com+%22embedded+firmware%22+OR+%22rtos+engineer%22+usa",
    "tesla": "https://www.google.com/search?q=site%3Atesla.com%2Fcareers+%22firmware%20engineer%22+%22embedded%20software%22",
    # **************************************************************************

    "cummins": "https://cummins.jobs/en/jobs/?search=embedded%20engineer&location=United+States",
    "john deere": "https://jobs.deere.com/search-jobs/embedded%20software%20engineer/USA", # Simplified search
    "siemens": "https://jobs.siemens.com/jobs?q=embedded%20engineer&country=USA",
    "qualcomm": "https://qualcomm.wd5.myworkdayjobs.com/External?q=embedded%20firmware&locationCountry=db69eabc446c11de98360015c5e6daf6",
    "raytheon technologies": "https://rtx.wd1.myworkdayjobs.com/RTX_Careers/0/refreshFacet/318c8bb6f553100021d223d978030000?p=embedded",
    
    # Modified/Existing Smart Search URLs
    "abb": "https://careers.abb/global/en/search-results?keywords=embedded&country=United%20States",
    "analog devices": "https://careers.analog.com/en/jobs?q=embedded&location=US",
    "continental": "https://jobs.continental.com/job-search-results/?keyword=embedded&country=United%20States",
    "aptiv": "https://www.linkedin.com/jobs/search?keywords=Embedded%20Software%20Engineer&location=United%20States&f_C=15668&f_TPR=2592000",
    "adobe": "https://www.linkedin.com/jobs/search?keywords=Embedded%20Software%20Engineer&location=United%20States&f_C=1419&f_TPR=2592000",
    "bosch": "https://jobs.bosch.com/en/?search=embedded&country=us",
    "amazon": "https://www.amazon.jobs/en/search?base_query=embedded&loc_query=USA",
    "apple": "https://jobs.apple.com/en-us/search?search=embedded&location=united-states-USA",
    "nvidia": "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite?q=embedded&locationCountry=db69eabc446c11de98360015c5e6daf6", 
    "intel": "https://jobs.intel.com/en/search-jobs/embedded/United%20States/599/1/2/6252001/39x76/-98x5/50/2", # Kept the current search, but should be checked if the new simpler one works better
    "boeing": "https://jobs.boeing.com/search-jobs/embedded/185/1",
}


# ==============================================================================
# 4. HELPER FUNCTIONS (No major changes here, logic is sound)
# ==============================================================================

def normalize_url(company_name: str, original_url: str) -> str:
    """Uses URL_OVERRIDES to get a better search-specific URL."""
    key = re.sub(r'[^\w\s]', '', company_name.lower().strip())
    
    for known_key, new_url in URL_OVERRIDES.items():
        if known_key in key:
            return new_url
    return original_url

def validate_us_job(text: str, url: str) -> Tuple[bool, str]:
    """Strictly filters out non-US locations."""
    combined = (text + " " + url).lower()
    international_terms = [
        "india", "bangalore", "pune", "china", "shanghai", "germany", "berlin", 
        "canada", "uk", "united kingdom", "france", "mexico", 
        "emea", "apac", "latam", "singapore", "australia", "ireland", "tokyo"
    ]
    for term in international_terms:
        if term in combined:
            return False, f"International Location ({term})"
    return True, "Assumed US (No international terms found)"

def calculate_score(text: str) -> Tuple[int, List[str]]:
    """Counts distinct resume keywords matched."""
    text_lower = text.lower()
    matches = []
    # Use re.search with word boundaries (\b) for better precision
    for kw in RESUME_KEYWORDS:
        if re.search(r'\b' + re.escape(kw) + r'\b', text_lower):
            matches.append(kw)
    matches = list(set(matches))
    return len(matches), matches

def load_companies(csv_path: str) -> List[Tuple[str, str]]:
    """Loads company name and URL from the input CSV."""
    companies = []
    if not Path(csv_path).exists():
        print(f"❌ Error: Input file '{csv_path}' not found. Please ensure it is in the same folder.")
        return []
        
    try:
        with open(csv_path, newline="", encoding="utf-8") as f:
            # Handle the complex CSV structure by using DictReader and normalizing field names
            reader = csv.reader(f)
            rows = list(reader)
            
            # Find the actual start of the data (assuming the row after the one containing "Company")
            header_row_index = -1
            for i, row in enumerate(rows):
                if any("Company" in cell for cell in row):
                    header_row_index = i
                    break
            
            if header_row_index == -1:
                # Fallback if "Company" is not found (assuming row 1 is data)
                data_start_row = 1
            else:
                data_start_row = header_row_index + 1

            
            # Use column indices 0 and 1 for Company and URL
            for row in rows[data_start_row:]:
                if len(row) < 2: continue
                
                company = row[0].strip()
                url = row[1].strip()
                
                if company and url and url.startswith("http"):
                    companies.append((company, url))
    except Exception as e:
        print(f"❌ Error reading CSV file: {e}")
        return []

    return companies

# ==============================================================================
# 5. CORE SCRAPER (OPTIMIZED FOR STABILITY AND AGGRESSION)
# ==============================================================================

def scrape_company(page: Any, company: str, url: str) -> List[Dict]:
    target_url = normalize_url(company, url)
    print(f"🔎 Scraping {company}...")
    if target_url != url:
        print(f"   ↳ Using Smart Search URL: {target_url}")

    # ** STABILITY IMPROVEMENT: Implement Retry Logic **
    max_retries = 2
    for attempt in range(max_retries):
        try:
            # Increased timeout to 50 seconds
            page.goto(target_url, wait_until="domcontentloaded", timeout=50000) 
            
            # Auto-scroll block
            try:
                # Scroll multiple times to load lazy-loaded content
                for _ in range(7):
                    page.evaluate("window.scrollBy(0, 1000)")
                    time.sleep(1.5)
            except Exception as scroll_e:
                 if "destroyed" not in str(scroll_e):
                    # Only print if it's not the normal context close interruption
                    print(f"   ⚠️ Scroll interrupted: {str(scroll_e)[:50]}...")
            
            # Successful load, break the retry loop
            break 
            
        except PlaywrightTimeoutError:
            print(f"   ⚠️ Timeout while loading page on attempt {attempt + 1}. Retrying...")
            time.sleep(5)
            if attempt == max_retries - 1:
                print("   ❌ Max retries reached. Continuing to scrape loaded content.")
                # We still break here to allow the scraping logic below to run on whatever loaded
                break 
        except Exception as e:
            print(f"   ❌ Failed to load page on attempt {attempt + 1}: {str(e)[:50]}...")
            time.sleep(5)
            if attempt == max_retries - 1:
                print("   ❌ Max retries reached. Skipping company.")
                return [] # Fully skip if all retries fail with network error


    valid_jobs = []
    seen_urls = set()
    
    # ** SCRAPING IMPROVEMENT: More Aggressive Selectors **
    selector_parts = [
        'a[href*="/job/"]',
        'li[role="listitem"] a[href]', 
        'div[role="row"] a[href]',
        'h2:is(:text-matches("embedded", "i")) a[href]',
        'h3:is(:text-matches("firmware", "i")) a[href]',
        '.job-title a[href]', # Common class for job titles
        '.card-title a[href]', # Common class for job titles in frameworks like Bootstrap
        'a:has-text("Embedded Software")',
    ]
    
    links_to_check = page.locator(", ".join(selector_parts))

    count = links_to_check.count()
    
    for i in range(min(count, 500)):
        text = ""
        href = ""
        try:
            el = links_to_check.nth(i)
            text = (el.inner_text() or el.text_content() or "").strip() 
            href = el.get_attribute("href")
            
            # Aggressive check for nested links (for container selectors)
            if not href or href == '#':
                internal_link = el.locator('a[href]').first
                if internal_link.count() > 0:
                    href = internal_link.get_attribute("href")
                    # Use the better/longer text if the container text was poor
                    internal_text = (internal_link.inner_text() or internal_link.text_content() or "").strip()
                    if len(internal_text) > len(text):
                        text = internal_text
                
            if not href or href == '#': continue 
            
        except Exception:
            continue

        if not text or len(text) < 10:
            continue
            
        full_url = urljoin(target_url, href)

        # 1. URL & Text Blocklist Check
        if any(b in full_url.lower() for b in URL_BLOCKLIST) or \
           any(b in text.lower() for b in URL_BLOCKLIST):
            continue

        # 2. Check Job Title Validity (Must contain "Engineer", "Developer", "Firmware", etc.)
        if not any(t in text.lower() for t in VALID_JOB_TITLES):
            continue

        # 3. Match Check: Must have high resume score OR a core embedded term
        score, keywords = calculate_score(text)
        is_core_embedded = any(core in text.lower() for core in CORE_EMBEDDED_TERMS)
        
        if score == 0 and not is_core_embedded:
            continue

        # 4. Location Check 
        is_us, location_reason = validate_us_job(text, href)
        if not is_us:
            continue

        # 5. Deduplication: Title + Base URL
        unique_key = (text.lower(), full_url.split('?')[0])
        if unique_key in seen_urls: 
            continue
        seen_urls.add(unique_key)

        valid_jobs.append({
            "Company": company,
            "Job Title": text,
            "Keywords": ", ".join(keywords),
            "Apply Link": full_url
        })

    if valid_jobs:
        print(f"   ✅ Found {len(valid_jobs)} relevant US-based jobs.")
    else:
        print(f"   ⚪ No relevant matches found.")

    return valid_jobs

# ==============================================================================
# 6. MAIN EXECUTION
# ==============================================================================

def main():
    print(f"--- Starting Optimized Embedded Job Scraper (v7) ---")
    print(f"Targeting: {len(RESUME_KEYWORDS)} resume keywords.")
    
    companies = load_companies(INPUT_COMPANY_FILE)
    if not companies: return

    print(f"Loaded {len(companies)} companies. Starting scrape.")
    
    all_results = []

    with sync_playwright() as p:
        try:
            # Use a single context for efficiency
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                ignore_https_errors=True
            )
            # Create a single page object for re-use
            page = context.new_page()
            
            for company, url in companies:
                results = scrape_company(page, company, url)
                all_results.extend(results)
                
                # Pause between companies to reduce detection risk
                time.sleep(3) 
                
            context.close()
            browser.close()
            
        except Exception as e:
            print(f"\nFATAL RUNTIME ERROR: {e}")

    if all_results:
        # Final deduplication based on Job Title and Company
        final_jobs = {}
        for job in all_results:
            key = (job['Company'], job['Job Title'])
            final_jobs[key] = job
            
        final_list = list(final_jobs.values())
            
        with open(OUTPUT_JOBS_FILE, "w", newline="", encoding="utf-8") as f:
            fieldnames = ["Company", "Job Title", "Keywords", "Apply Link"]
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(final_list)
            
        print("\n==================================================")
        print(f"🎉 Success! Saved {len(final_list)} verified jobs to '{OUTPUT_JOBS_FILE}'")
        print("==================================================")
    else:
        print("\n⚠️ No jobs found.")

if __name__ == "__main__":
    main()