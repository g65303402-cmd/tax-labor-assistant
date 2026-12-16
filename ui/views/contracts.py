"""계약서함 페이지: 직원 선택 → 계약서 만들기(서버 저장) → 이력에서 열어 미리보기·PDF/워드 내려받기·삭제.

- 필수값이 모자라면(saved:false) 저장되지 않았음을 밝히고 부족한 항목과 [직원 정보 수정하러 가기]를 보인다.
- 문서 미리보기·내려받기는 AI 상담과 같은 components.render_documents(app.documents의 to_pdf·to_docx)를 쓴다.
- 만들기·삭제 버튼은 요청 중 비활성 (ui.session.start_action/take_action). 삭제는 확인 대화상자 한 단계.
직원 데이터는 HTTP API로만 다룬다. 로그·토스트에 이름을 넣지 않는다.
"""
from __future__ import annotations

import html

import streamlit as st

from ui.components import empty_state, error_box, page_header, render_documents
from ui.erp_helpers import (
    CONTRACT_RETENTION_NOTE,
    FREELANCER_CONTRACT_NOTICE,
    candidate_label,
    contract_candidates,
    contract_rows,
    created_label,
    kst_today,
    missing_needs_business,
)
from ui.session import (
    api,
    cancel_action,
    finish_action,
    is_busy,
    pending_action,
    release_other_actions,
    start_action,
    take_action,
)

SS = st.session_state
CREATE, DELETE = "contract-create", "contract-delete"
DOC_TITLE = "근로계약서"
SCOPES = ("선택한 직원", "전체")


def flash(message: str, kind: str = "ok") -> None:
    SS["ct_flash"] = (kind, message)


def keep_employee() -> None:
    """다른 페이지에 다녀와도 고른 직원을 유지한다."""
    SS["ct_emp_saved"] = SS.get("ct_emp")
    SS.pop("ct_missing", None)


def go_edit(employee_id: int) -> None:
    SS["employees_tab"] = "직원"
    SS["edit_employee_id"] = employee_id


def go_business() -> None:
    SS["employees_tab"] = "사업장 정보"


def go_add() -> None:
    SS["employees_tab"] = "직원"
    SS["employees_mode"] = "add"


def table_key() -> str:
    return f"ct_table_{SS.get('ct_table_ver', 0)}"


def close_contract() -> None:
    SS.pop("ct_open", None)
    SS["ct_table_ver"] = SS.get("ct_table_ver", 0) + 1  # 표 선택도 비운다


def on_table_select() -> None:
    rows = SS.get(table_key(), {}).get("selection", {}).get("rows", [])
    ids = SS.get("ct_row_ids", [])
    if rows and rows[0] < len(ids):
        SS["ct_open"] = ids[rows[0]]


# ---------- 만들기 ----------
def run_create(employee_id: int) -> None:
    with st.spinner("계약서를 만드는 중…"):
        res = api("POST", f"/employees/{employee_id}/contracts")
    if res.ok and res.data.get("saved"):
        cid = res.data["contract_id"]
        SS.setdefault("ct_cache", {})[cid] = {
            "id": cid, "employee_id": employee_id, "created_at": res.data.get("created_at"),
            "contract_markdown": res.data.get("contract_markdown", ""),
        }
        SS.setdefault("ct_extra", {})[cid] = {"warnings": res.data.get("warnings") or [],
                                              "legal_basis": res.data.get("legal_basis")}
        SS.pop("ct_missing", None)
        SS["ct_open"] = cid
        SS["ct_table_ver"] = SS.get("ct_table_ver", 0) + 1
        flash("계약서함에 저장했습니다.")
    elif res.ok:
        SS["ct_missing"] = {"employee_id": employee_id, "fields": res.data.get("missing_fields") or [],
                            "warnings": res.data.get("warnings") or []}
    else:
        SS["ct_error"] = res


def render_missing(missing: dict) -> None:
    fields = missing.get("fields") or []
    body = "\n".join(f"- {f}" for f in fields)
    with st.container(key="ct-missing"):
        st.warning(f"**계약서에 필요한 정보가 부족해 저장되지 않았습니다.**\n\n{body}", icon=":material/assignment_late:")
        st.caption("직원 정보 수정 화면에서 ‘계약서에 필요한 정보’를 펼쳐 채운 뒤 다시 만들어 주세요.")
        with st.container(horizontal=True, gap="small", key="ct-missing-actions"):
            if st.button("직원 정보 수정하러 가기", icon=":material/edit:", key="ct-go-edit",
                         on_click=go_edit, args=(missing["employee_id"],)):
                st.switch_page("views/employees.py")
            if missing_needs_business(fields) and st.button(
                "사업장 정보 입력하러 가기", icon=":material/storefront:", key="ct-go-business", on_click=go_business,
            ):
                st.switch_page("views/employees.py")


# ---------- 삭제 대화상자 ----------
def close_delete() -> None:
    """X·바깥 클릭으로 닫으면 상태를 지운다 (아무것도 지우지 않는다)."""
    SS.pop("ct_delete", None)


def open_delete(contract_id: int, name: str, created: str) -> None:
    SS["ct_delete"] = {"id": contract_id, "name": name, "created": created}


@st.dialog("계약서 삭제", width="small", on_dismiss=close_delete)
def delete_dialog() -> None:
    state = SS.get("ct_delete")
    if not state:
        return
    st.markdown(f"**{state['name']}** 근로계약서 ({state['created']})를 삭제할까요?")
    st.error(CONTRACT_RETENTION_NOTE, icon=":material/gavel:")
    st.caption("삭제 전에 PDF·워드로 내려받아 두세요.")
    if state.get("error"):
        error_box(state.pop("error"), "ct-del")
    with st.container(horizontal=True, gap="small", key="ct-del-actions"):
        st.button("삭제", icon=":material/delete:", key="ct-del-confirm", disabled=is_busy(),
                  on_click=start_action, args=(DELETE, {"id": state["id"]}))
        if st.button("취소", key="ct-del-cancel", disabled=is_busy()):
            SS.pop("ct_delete", None)
            st.rerun()
    if (payload := take_action(DELETE)) is not None:
        try:
            if payload.get("id") == state["id"]:
                res = api("DELETE", f"/contracts/{state['id']}")
                if res.ok or res.status == 404:
                    SS.pop("ct_delete", None)
                    SS.get("ct_cache", {}).pop(state["id"], None)
                    close_contract()
                    flash("계약서를 삭제했습니다." if res.ok else "이미 삭제된 계약서입니다. 목록을 새로 불러왔습니다.",
                          "ok" if res.ok else "info")
                else:
                    state["error"] = res
        finally:
            finish_action()
        st.rerun()  # 상태가 남아 있으면(실패) 대화상자가 다시 열려 오류를 보여 준다


# ---------- 계약서 보기 ----------
def load_contract(contract_id: int) -> dict | None:
    """본문은 바뀌지 않으므로 한 번 읽으면 세션에 둔다. 없으면 None (목록 새로고침)."""
    cache = SS.setdefault("ct_cache", {})
    if contract_id in cache:
        return cache[contract_id]
    with st.spinner("계약서를 불러오는 중…"):
        res = api("GET", f"/contracts/{contract_id}")
    if res.ok:
        cache[contract_id] = res.data
        return res.data
    if res.status == 404:
        close_contract()
        flash("이미 삭제되었거나 없는 계약서입니다. 목록을 새로 불러왔습니다.", "info")
        st.rerun()
    error_box(res, "ct-get")
    return None


def render_viewer(contract: dict, names: dict[int, str], demo: bool) -> None:
    cid = contract["id"]
    name = names.get(contract.get("employee_id")) or "(삭제된 직원)"
    created = created_label(contract.get("created_at"))
    with st.container(key="ct-viewer"):
        with st.container(horizontal=True, vertical_alignment="center", gap="small", key="ct-viewer-head"):
            st.markdown(f"**{html.escape(name)} 근로계약서** <span class='muted'>· 작성 {html.escape(str(created))}</span>",
                        unsafe_allow_html=True)
            st.button("닫기", icon=":material/close:", key="ct-close", type="tertiary", on_click=close_contract)
        if demo:
            st.caption(":material/science: 가상 샘플 계약서입니다. 법적 효력이 없습니다.")
        extra = (SS.get("ct_extra") or {}).get(cid) or {}
        for warning in extra.get("warnings") or []:
            st.warning(warning, icon=":material/warning:")
        render_documents([{"markdown": contract.get("contract_markdown", ""), "title": DOC_TITLE}], f"ct-{cid}")
        if extra.get("legal_basis"):
            with st.expander("근거 법령", icon=":material/gavel:"):
                st.markdown(extra["legal_basis"])
        st.button("이 계약서 삭제", icon=":material/delete:", key="ct-delete", disabled=is_busy(),
                  on_click=open_delete, args=(cid, name, created))
        if (SS.get("ct_delete") or {}).get("id") == cid:
            delete_dialog()


# ---------- 페이지 ----------
demo = page_header("계약서함", "직원 정보로 근로계약서를 만들고 PDF·워드로 내려받습니다.")
release_other_actions("contract-")
if pending_action(DELETE) is not None and not SS.get("ct_delete"):  # 삭제는 대화상자 안에서만 실행한다
    cancel_action()
if flash_msg := SS.pop("ct_flash", None):
    kind, text = flash_msg
    if kind == "ok":
        st.toast(text, icon=":material/check_circle:")
    else:
        st.info(text, icon=":material/info:")

with st.spinner("직원 목록을 불러오는 중…"):
    employees_res = api("GET", "/employees")
if not employees_res.ok:
    error_box(employees_res, "ct-employees")
    st.stop()
employees: list[dict] = employees_res.data.get("employees", [])
names = {e["id"]: e.get("name", "") for e in employees}

if not employees:
    if empty_state("contracts-noemp", ":material/group_add:",
                   "먼저 직원을 등록하세요. 등록한 직원 정보로 근로계약서를 만듭니다.",
                   button="직원 추가", on_click=go_add):
        st.switch_page("views/employees.py")
    st.stop()

today = kst_today()
candidates = contract_candidates(employees, today)
by_id = {e["id"]: e for e in candidates}
ids = list(by_id)
if SS.get("ct_emp") not in ids:
    saved = SS.get("contracts_employee_id") or SS.get("ct_emp_saved")
    SS["ct_emp"] = saved if saved in ids else ids[0]
open_id = SS.get("ct_open")
busy = is_busy()

with st.container(border=True, key="ct-create"):
    st.markdown("**새 계약서 만들기**")
    st.caption("저장된 직원·사업장 정보로 근로계약서를 만들어 계약서함에 저장합니다. 같은 직원에게 여러 번 만들 수 있습니다.")
    employee_id = st.selectbox("직원", ids, format_func=lambda i: candidate_label(by_id[i], today), key="ct_emp",
                               on_change=keep_employee, disabled=busy)
    freelancer = by_id[employee_id].get("employment_type") == "freelancer"
    if freelancer:
        st.info(FREELANCER_CONTRACT_NOTICE, icon=":material/info:")
    st.button("계약서 만들기", icon=":material/note_add:", key="ct-create-btn",
              type="secondary" if open_id else "primary",  # 계약서를 열어 두면 PDF 내려받기가 primary
              disabled=freelancer or busy, on_click=start_action, args=(CREATE, {"id": employee_id}))

if (payload := take_action(CREATE)) is not None:
    try:
        target = payload.get("id")
        if target in by_id and by_id[target].get("employment_type") != "freelancer":
            run_create(target)
    finally:
        finish_action()
    st.rerun()

if err := SS.pop("ct_error", None):
    if err.status == 400:  # 프리랜서·데모 계약서 한도 등 서버 문구
        st.warning(err.error, icon=":material/info:")
    elif err.status == 404:
        st.warning("이미 삭제된 직원입니다. 목록을 새로 불러왔습니다.", icon=":material/info:")
    else:
        error_box(err, "ct-create")

missing = SS.get("ct_missing")
if missing and missing.get("employee_id") == employee_id:
    render_missing(missing)

if open_id is not None and (contract := load_contract(open_id)) is not None:
    render_viewer(contract, names, demo)

st.subheader("계약서 이력")
scope = st.segmented_control("보기", SCOPES, key="ct_scope", default=SCOPES[0], label_visibility="collapsed")
params = {"employee_id": employee_id} if scope != "전체" else None
with st.spinner("계약서 이력을 불러오는 중…"):
    listed = api("GET", "/contracts", params=params)
if not listed.ok:
    error_box(listed, "ct-list")
else:
    rows = contract_rows(listed.data.get("contracts", []))
    if not rows:
        if params and freelancer:
            st.caption(":material/folder_open: 프리랜서는 근로계약서를 만들지 않으므로 이력이 없습니다.")
        else:
            who = "이 직원의" if params else "저장된"
            st.caption(f":material/folder_open: {who} 계약서가 아직 없습니다. 위에서 [계약서 만들기]를 눌러 보세요.")
    else:
        SS["ct_row_ids"] = [r["id"] for r in rows]
        st.dataframe(
            [{k: v for k, v in r.items() if k != "id"} for r in rows],
            hide_index=True, key=table_key(), on_select=on_table_select, selection_mode="single-row",
            column_order=("작성 시각", "직원", "계약 형태"),
        )
        st.caption(":material/touch_app: 표에서 계약서를 고르면 미리보기 · PDF·워드 내려받기 · 삭제를 할 수 있습니다.")
st.caption(f":material/inventory_2: {CONTRACT_RETENTION_NOTE}")
