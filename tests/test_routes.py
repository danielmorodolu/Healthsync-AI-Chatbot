from conftest import FakeResponse, sign_in


def single_question(symptom_id="s_21", name="Headache"):
    return {
        "type": "single",
        "text": f"Do you have {name.lower()}?",
        "items": [{"id": symptom_id, "name": name, "choices": [
            {"id": "present", "label": "Yes"}, {"id": "absent", "label": "No"}, {"id": "unknown", "label": "Don't know"}]}],
    }


def diagnosis(question=None, should_stop=False, probability=0.3):
    return FakeResponse(200, {
        "question": question,
        "conditions": [{"id": "c_1", "name": "Common cold", "probability": probability}],
        "should_stop": should_stop,
    })


# Sign-in checks

def test_signed_out_users_are_redirected_from_pages(client):
    for path in ["/chat", "/profile", "/health_data", "/edit_profile", "/health_dashboard", "/fitbit_info"]:
        response = client.get(path)
        assert response.status_code == 302, path


def test_signed_out_users_cannot_call_the_api(client):
    for path in ["/chat", "/reset", "/health_data", "/edit_profile"]:
        response = client.post(path, json={})
        assert response.status_code == 401, path


def test_debug_token_endpoint_is_gone(client):
    sign_in(client, access_token="secret-token")
    assert client.get("/debug/token").status_code == 404


# One user can't touch another user's data

def test_user_id_in_request_body_is_ignored(client, services):
    sign_in(client, "auth0|mallory")
    response = client.post("/health_data", json={"user_id": "auth0|alice", "temperature": 39})
    assert response.status_code == 200
    sessions = services["session_manager"].sessions
    assert sessions["auth0|mallory"]["manual_health_data"] == {"temperature": 39.0}
    assert "auth0|alice" not in sessions


def test_reset_only_affects_signed_in_user(client, services):
    manager = services["session_manager"]
    manager.get_session("auth0|alice")["evidence"] = [{"id": "s_21", "choice_id": "present"}]
    sign_in(client, "auth0|mallory")
    client.post("/reset", json={"user_id": "auth0|alice"})
    assert manager.sessions["auth0|alice"]["evidence"]


# Input validation

def test_health_data_rejects_nonsense(client):
    sign_in(client)
    assert client.post("/health_data", json={"temperature": "hot"}).status_code == 400
    assert client.post("/health_data", json={"temperature": 60}).status_code == 400
    assert client.post("/health_data", json={"blood_pressure_systolic": 80, "blood_pressure_diastolic": 120}).status_code == 400
    assert client.post("/health_data", json={}).status_code == 400


def test_profile_rejects_under_18_and_unsupported_sex(client):
    sign_in(client)
    assert client.post("/edit_profile", json={"age": 16, "sex": "male"}).status_code == 400
    assert client.post("/edit_profile", json={"age": 30, "sex": "other"}).status_code == 400
    assert client.post("/edit_profile", json={"age": 30, "sex": "female"}).status_code == 200


def test_chat_rejects_under_18(client, http):
    sign_in(client)
    data = client.post("/chat", json={"input": "headache", "age": 15, "sex": "male"}).get_json()
    assert "18" in data["message"]
    assert http.calls == []


# The interview

def test_full_interview_ends_with_emergency_triage(client, http, services):
    http.add("POST", r"/parse$", FakeResponse(200, {"mentions": [{"id": "s_50", "choice_id": "present"}]}))
    http.add("POST", r"/diagnosis$", diagnosis(single_question()), diagnosis(None, should_stop=True, probability=0.8))
    http.add("POST", r"/triage$", FakeResponse(200, {"triage_level": "emergency_ambulance"}))
    sign_in(client)

    first = client.post("/chat", json={"input": "crushing chest pain", "age": 55, "sex": "male"}).get_json()
    assert first["follow_up"]["options"] == ["Yes", "No", "Don't know"]
    assert "Common cold" not in first["message"]
    assert first["triage_level"] is None

    final = client.post("/chat", json={"answer": "Yes", "age": 55, "sex": "male"}).get_json()
    assert final["triage_level"] == "emergency_ambulance"
    assert final["is_emergency"] is True
    assert "Call 999" in final["message"]

    triage_call = http.calls_to(r"/triage$")[0]
    assert triage_call["json"]["evidence"] == [
        {"id": "s_50", "choice_id": "present", "source": "initial"},
        {"id": "s_21", "choice_id": "present"},
    ]
    # Same interview ID throughout, sent as a header
    interview_ids = {c["headers"]["Interview-Id"] for c in http.calls}
    assert len(interview_ids) == 1

    # The interview resets, but the user's profile is kept
    user_session = services["session_manager"].sessions["auth0|alice"]
    assert user_session["evidence"] == []
    assert user_session["age"] == 55


def test_readings_are_added_once_not_every_message(client, http, services):
    http.add("POST", r"/parse$", FakeResponse(200, {"mentions": [{"id": "s_21", "choice_id": "present"}]}))
    http.add("POST", r"/diagnosis$", diagnosis(single_question("s_30", "Cough")))
    sign_in(client)
    client.post("/health_data", json={"temperature": 38.5})

    client.post("/chat", json={"input": "headache", "age": 30, "sex": "female"})
    client.post("/chat", json={"answer": "No", "age": 30, "sex": "female"})
    client.post("/chat", json={"answer": "No", "age": 30, "sex": "female"})

    last_evidence = http.calls_to(r"/diagnosis$")[-1]["json"]["evidence"]
    ids = [e["id"] for e in last_evidence]
    assert ids.count("s_98") == 1 and ids.count("s_100") == 1


def test_interview_stops_at_max_questions(client, http):
    http.add("POST", r"/parse$", FakeResponse(200, {"mentions": [{"id": "s_21", "choice_id": "present"}]}))
    http.add("POST", r"/diagnosis$", diagnosis(single_question("s_30", "Cough")))
    http.add("POST", r"/triage$", FakeResponse(200, {"triage_level": "self_care"}))
    sign_in(client)
    client.post("/chat", json={"input": "headache", "age": 30, "sex": "male"})
    replies = [client.post("/chat", json={"answer": "No", "age": 30, "sex": "male"}).get_json() for _ in range(10)]
    assert replies[-1]["triage_level"] == "self_care"
    assert all(r["triage_level"] is None for r in replies[:-1])


def test_infermedica_outage_gives_friendly_error(client, http):
    http.add("POST", r"/parse$", FakeResponse(200, {"mentions": [{"id": "s_21", "choice_id": "present"}]}))
    http.add("POST", r"/diagnosis$", FakeResponse(503, {}))
    sign_in(client)
    data = client.post("/chat", json={"input": "headache", "age": 30, "sex": "male"}).get_json()
    assert "unavailable" in data["message"]


def test_answer_without_a_question_asks_for_symptoms(client, http):
    sign_in(client)
    data = client.post("/chat", json={"answer": "Yes", "age": 30, "sex": "male"}).get_json()
    assert "symptoms" in data["message"]


def test_pages_render_for_signed_in_user(client):
    sign_in(client)
    chat = client.get("/chat").get_data(as_text=True)
    assert "not a medical diagnosis" in chat
    assert "user_id" not in chat
    for path in ["/profile", "/health_data", "/edit_profile", "/health_dashboard", "/fitbit_info"]:
        assert client.get(path).status_code == 200, path


def test_ticking_none_of_the_boxes_is_a_valid_answer(client, http):
    group = {"type": "group_multiple", "text": "Any of these?", "items": [
        {"id": "s_10", "name": "Nausea", "choices": []}, {"id": "s_11", "name": "Vomiting", "choices": []}]}
    http.add("POST", r"/parse$", FakeResponse(200, {"mentions": [{"id": "s_21", "choice_id": "present"}]}))
    http.add("POST", r"/diagnosis$", diagnosis(group), diagnosis(single_question("s_30", "Cough")))
    sign_in(client)
    client.post("/chat", json={"input": "headache", "age": 30, "sex": "male"})
    reply = client.post("/chat", json={"answer": [], "age": 30, "sex": "male"}).get_json()
    assert reply["follow_up"]["text"] == "Do you have cough?"
    evidence = http.calls_to(r"/diagnosis$")[-1]["json"]["evidence"]
    assert {"id": "s_10", "choice_id": "absent"} in evidence and {"id": "s_11", "choice_id": "absent"} in evidence
