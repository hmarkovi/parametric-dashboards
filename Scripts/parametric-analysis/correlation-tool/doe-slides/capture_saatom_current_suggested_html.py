from pathlib import Path
import time

from selenium import webdriver
from selenium.webdriver.edge.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import Select

BASE = Path(r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE")
HTML = BASE / "NVL_100MHz_DOE_all_domains_vf_curve_optimizer.html"

options = Options()
options.binary_location = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
options.add_argument("--headless=new")
options.add_argument("--window-size=1600,1000")
options.add_argument("--hide-scrollbars")

driver = webdriver.Edge(options=options)
try:
    driver.get(HTML.as_uri())
    time.sleep(2)

    domain_select = Select(driver.find_element(By.ID, "domainSelect"))
    options = domain_select.options
    sa_option = next((o for o in options if "SA_ATOM" in o.text or "SA-ATOM" in o.text or "SA-Atom" in o.text), None)
    if sa_option is None:
        raise RuntimeError("Could not find SA-ATOM in domain dropdown")
    domain_select.select_by_visible_text(sa_option.text)
    time.sleep(1)

    def set_points(values, name):
        driver.execute_script("document.getElementById('clearBtn').click();")
        time.sleep(0.3)
        for value in values:
            driver.execute_script("""
                const target = arguments[0];
                const chips = [...document.querySelectorAll('#freqGrid .freq-chip')];
                const chip = chips.find(x => x.textContent.trim().startsWith(target + ' GHz'));
                if (chip && !chip.classList.contains('forced')) chip.click();
            """, str(value))
            time.sleep(0.1)
        time.sleep(1)

        grid = driver.find_element(By.ID, "freqGrid")
        selected_count = driver.find_element(By.ID, "selectedCount")
        grid.screenshot(str(BASE / f"SA_ATOM_{name}_select_points.png"))
        print(name, "selected", selected_count.text)
        print(name, "generalStats", driver.find_element(By.ID, "generalStats").text.replace("\n", " | "))

        top = driver.find_element(By.ID, "chartTop")
        bottom = driver.find_element(By.ID, "chartBottom")
        top.screenshot(str(BASE / f"SA_ATOM_{name}_vf_curve_top.png"))
        bottom.screenshot(str(BASE / f"SA_ATOM_{name}_interpolation_error_bottom.png"))

    # From slide 18 SA_ATOM table. 4.0 GHz is outside the original DOE HTML grid (3.8 GHz max),
    # so the screenshot uses the exact 3.8 GHz max point available in the HTML while the card text
    # preserves the foil 18 label of 4.0 GHz.
    set_points([1.3, 2.4, 3.0, 3.6, 3.8], "current_FM")
    set_points([1.2, 2.1, 2.9, 3.8], "suggested_FM")
finally:
    driver.quit()
