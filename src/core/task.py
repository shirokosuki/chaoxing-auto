# -*- coding: utf-8 -*-
import re
from typing import List, Dict
from playwright.sync_api import BrowserContext


def is_readonly_status(status: str) -> bool:
    """只排除明确不能继续作答的状态。未交的作业也可能已有 answerId。"""
    value = re.sub(r"\s+", "", status or "").lower()
    return value in {
        "已交", "已提交", "待批阅", "已批阅", "已完成", "已截止", "已结束", "已过期",
        "待批改", "已批改", "已评分", "批阅中", "只读", "已关闭", "未开始",
        "done", "submitted", "graded", "expired", "closed", "completed",
    }


class TaskFinder:
    """Find assignments/homework for a given course."""

    def __init__(self, base_url: str = "https://mooc1.chaoxing.com/mooc2/work/list"):
        self.base_url = base_url

    def find_tasks(self, context: BrowserContext, course: Dict, timeout: int = 30000) -> List[Dict]:
        """
        Fetch homework/assignment list for a course.
        course dict must contain at least 'href' (the stucoursemiddle link) or 'clazzid' and 'cpi'.
        Returns list of dicts: {title, relation_id, type, status, href, course_name}
        """
        page = context.new_page()
        try:
            # Navigate to course page
            href = course.get("href", "")
            if not href:
                raise ValueError("course must contain 'href'")
            
            page.goto(href, wait_until="networkidle", timeout=timeout)
            page.wait_for_timeout(3000)
            
            # Find and click 作业 tab
            tabs = page.query_selector_all("li")
            for tab in tabs:
                try:
                    if 'zy' in (tab.get_attribute('dataname') or ''):
                        tab.click()
                        page.wait_for_timeout(5000)
                        break
                except Exception:
                    pass
            
            # Find work iframe
            work_frame = None
            for frame in page.frames:
                if 'work/list' in frame.url:
                    work_frame = frame
                    break
            
            if not work_frame:
                return []
            
            # 等 iframe 内作业列表动态渲染（新结构：每条作业是一个 li[onclick*="goTask"]）
            try:
                work_frame.wait_for_selector("li[onclick*='goTask']", timeout=15000)
            except Exception:
                pass
            work_frame.wait_for_timeout(2000)
            
            # 新结构：题目/作答入口在 li[onclick*="goTask"] 的 data 属性（完整 work/task URL）
            # 标题在 p.overHidden*.fl，状态在 p.status.fl；不再依赖 a[href*="relationId"]
            assignments = []
            for li in work_frame.query_selector_all("li[onclick*='goTask']"):
                try:
                    data_url = (li.get_attribute("data") or "").strip()
                    title_el = li.query_selector("p[class*='overHidden']") or li.query_selector(".fl")
                    title = (title_el.inner_text() or "").strip() if title_el else ""
                    status_el = li.query_selector("p.status") or li.query_selector(".status")
                    status = (status_el.inner_text() or "").strip() if status_el else ""
                    
                    work_match = re.search(r'workId=(\d+)', data_url)
                    answer_match = re.search(r'answerId=(\d+)', data_url)
                    
                    assignments.append({
                        "title": title,
                        "href": data_url,
                        "relation_id": work_match.group(1) if work_match else "",
                        "type": "",
                        "status": status,
                        "course_name": course.get("name", ""),
                        "answer_url": data_url,
                        "work_id": work_match.group(1) if work_match else "",
                        "answer_id": answer_match.group(1) if answer_match else "",
                    })
                except Exception:
                    continue
            
            return assignments
        finally:
            page.close()
