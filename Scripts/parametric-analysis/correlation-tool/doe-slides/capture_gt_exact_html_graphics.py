from pathlib import Path
import time
from selenium import webdriver
from selenium.webdriver.edge.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import Select

HTML = r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE\NVL_100MHz_DOE_all_domains_vf_curve_optimizer.html"
OUT = Path(r"R:\Products\NVL\NVL-AX\Analysis\100MHZ DOE")

options = Options()
options.binary_location = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
options.add_argument("--headless=new")
options.add_argument("--window-size=1600,1000")
options.add_argument("--hide-scrollbars")
driver = webdriver.Edge(options=options)
try:
    driver.get(Path(HTML).as_uri())
    time.sleep(2)

    Select(driver.find_element(By.ID, "domainSelect")).select_by_index(
        next(
            i
            for i, o in enumerate(
                driver.find_element(By.ID, "domainSelect").find_elements(By.TAG_NAME, "option")
            )
            if "GT" in o.text
        )
    )
    time.sleep(1)

    def set_points(values, name):
        driver.execute_script("document.getElementById('clearBtn').click();")
        time.sleep(0.3)
        for value in values:
            driver.execute_script("""
                const target = arguments[0];
                const chips = [...document.querySelectorAll('#freqGrid .freq-chip')];
                const chip = chips.find(x => x.textContent.trim().startsWith(target + ' GHz'));
                if (chip) { chip.click(); }
            """, value)
            time.sleep(0.1)
        time.sleep(1)
        top = driver.find_element(By.ID, "chartTop")
        bottom = driver.find_element(By.ID, "chartBottom")
        top.screenshot(str(OUT / f"{name}_vf_curve_top.png"))
        bottom.screenshot(str(OUT / f"{name}_interpolation_error_bottom.png"))
        print(name, "selected", driver.find_element(By.ID, "selectedCount").text)

    set_points(["0.4", "0.6", "1.3", "2.0", "2.2", "2.9"], "GT_candidate_6")
    set_points(["0.4", "0.6", "1.3", "2.2", "2.9"], "GT_final_5")
finally:
    driver.quit()
