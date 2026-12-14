# -*- coding: utf-8 -*-
import sys
import os
import json

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from playwright.sync_api import sync_playwright
from src.core.auth import AuthManager
from src.core.course import CourseFinder
from src.core.task import TaskFinder


def main():
    auth = AuthManager(storage_path='data/auth.json')
    
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(storage_state='data/auth.json')
        
        # Find courses
        course_finder = CourseFinder()
        courses = course_finder.find_courses(context)
        print(f"Found {len(courses)} courses")
        
        if not courses:
            print("No courses found")
            return
        
        # Save courses
        with open('data/courses.json', 'w', encoding='utf-8') as f:
            json.dump({'url': course_finder.base_url, 'courses': courses}, f, ensure_ascii=False, indent=2)
        
        # Find tasks for first course
        task_finder = TaskFinder()
        sample = courses[1] if len(courses) > 1 else courses[0]
        print(f"\nFinding tasks for: {sample['name']}")
        
        assignments = task_finder.find_tasks(context, sample)
        print(f"Found {len(assignments)} assignments")
        for i, a in enumerate(assignments):
            print(f"[{i+1}] {a['title']} | status={a['status']} | relationId={a['relation_id']}")
        
        # Save assignments
        with open('data/assignments.json', 'w', encoding='utf-8') as f:
            json.dump({'course': sample, 'assignments': assignments}, f, ensure_ascii=False, indent=2)
        
        browser.close()


if __name__ == '__main__':
    main()
