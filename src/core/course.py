# -*- coding: utf-8 -*-
import re
from typing import List, Dict
from playwright.sync_api import BrowserContext, TimeoutError as PlaywrightTimeoutError

from src.core.auth import is_login_page


class CourseFinder:
    """Find and parse Chaoxing courses."""

    def __init__(self, base_url: str = "https://mooc2-ans.chaoxing.com/visit/interaction"):
        self.base_url = base_url

    def find_courses(self, context: BrowserContext, timeout: int = 30000) -> List[Dict]:
        """
        Fetch course list from Chaoxing.
        Returns list of dicts: {name, clazzid, cpi, href, raw_text}
        """
        page = context.new_page()
        try:
            try:
                page.goto(self.base_url, wait_until="networkidle", timeout=timeout)
                page.wait_for_timeout(3000)  # wait for dynamic rendering
            except PlaywrightTimeoutError:
                if not is_login_page(page.url):
                    raise
            if is_login_page(page.url):
                raise RuntimeError("学习通登录已失效，请点击工作台右上角的“重新登录”。")

            name_els = page.query_selector_all(".course-name")
            courses = []

            for name_el in name_els:
                try:
                    name = name_el.get_attribute("title") or name_el.inner_text().strip()
                    
                    href = ""
                    parent_a = name_el.query_selector("xpath=ancestor::a[1]")
                    if parent_a:
                        href = parent_a.get_attribute("href") or ""

                    if not href:
                        parent_li = name_el.query_selector("xpath=ancestor::li[1]")
                        if parent_li:
                            link_el = parent_li.query_selector('a[href*="clazzid"]')
                            if link_el:
                                href = link_el.get_attribute("href") or ""

                    clazz_match = re.search(r'clazzid=(\d+)', href)
                    cpi_match = re.search(r'cpi=(\d+)', href)

                    courses.append({
                        "name": name,
                        "clazzid": clazz_match.group(1) if clazz_match else "",
                        "cpi": cpi_match.group(1) if cpi_match else "",
                        "href": href,
                        "raw_text": name_el.inner_text().strip(),
                    })
                except Exception:
                    continue

            return courses
        finally:
            page.close()
