"""테스트 공통 설정.

테스트가 가짜 대화로 에이전트를 부를 때 Langfuse에 기록이 쌓이지 않게 관측을 끈다.
(.env에 Langfuse 키가 있으면 테스트 실행마다 가짜 trace가 저장되던 문제)
환경변수는 .env보다 우선하므로 app 모듈을 불러오기 전에 비워 둔다.
"""
import os

os.environ["LANGFUSE_PUBLIC_KEY"] = ""
os.environ["LANGFUSE_SECRET_KEY"] = ""
