from enum import Enum


class EngineState(Enum):
    IDLE = "idle"
    LOGINNING = "loginning"
    VIDEO = "video"
    FETCHING_COURSES = "fetching_courses"
    FETCHING_ASSIGNMENTS = "fetching_assignments"
    FETCHING_QUESTIONS = "fetching_questions"
    ANSWERING = "answering"
    REVIEWING = "reviewing"
    SUBMITTING = "submitting"
    PAUSED = "paused"
    STOPPING = "stopping"
    STOPPED = "stopped"
    ERROR = "error"
    FINISHED = "finished"
    READY = "ready"
