import os
import time
import json
from typing import Dict, Any, List, Optional
from fastapi import FastAPI, BackgroundTasks, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, FileResponse
from pydantic import BaseModel

import re
from orchestrator import PerturbationOrchestrator
from core.profile_parser import ProfileParser, ProfileValidationError
from core.apk_parser import parse_apk_metadata
from core.benchmark_catalog import STRESS_SCENARIOS, FDROID_CORPUS_25

app = FastAPI(
    title="HEART - Environmental Perturbation Engine API",
    description="REST API for Context-Aware Environmental Perturbation Engine",
    version="1.0.0"
)

# Normalize double slashes middleware (handles baseUrl with trailing slash e.g. {{baseUrl}}/api/status)
@app.middleware("http")
async def normalize_slashes_middleware(request: Request, call_next):
    raw_path = request.scope.get("path", "")
    if "//" in raw_path:
        request.scope["path"] = re.sub(r"/+", "/", raw_path)
    return await call_next(request)

# Enable CORS for Vite frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Event log and attribution report live here whatever directory the server was started from.
# The test suite points HEART_C1_DATA_DIR at a temporary directory.
DATA_DIR = os.environ.get("HEART_C1_DATA_DIR") or os.path.dirname(os.path.abspath(__file__))

# Global orchestrator singleton instance
orchestrator = PerturbationOrchestrator(log_path=os.path.join(DATA_DIR, "perturbation_event_log.json"))

# Mount Static Directories for Desktop UI and Publication Results
DESKTOP_UI_DIR = os.path.join(os.path.dirname(__file__), "desktop_ui")
RESULTS_DIR = os.path.join(os.path.dirname(__file__), "results")
os.makedirs(DESKTOP_UI_DIR, exist_ok=True)
os.makedirs(RESULTS_DIR, exist_ok=True)
app.mount("/results", StaticFiles(directory=RESULTS_DIR), name="results")

@app.get("/heart_studio", response_class=HTMLResponse)
@app.get("/c1_studio", response_class=HTMLResponse)
@app.get("/studio", response_class=HTMLResponse)
@app.get("/desktop", response_class=HTMLResponse)
def get_desktop_studio():
    """Serves the native Windows Desktop Studio interface for HEART Platform."""
    index_file = os.path.join(DESKTOP_UI_DIR, "index.html")
    if os.path.exists(index_file):
        with open(index_file, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse("<h3>Desktop UI index.html not found</h3>", status_code=404)

@app.get("/")
def root(request: Request):
    accept = request.headers.get("accept", "")
    if "text/html" in accept:
        return get_desktop_studio()
    return {
        "system": "HEART Unified Mobile Robustness Platform",
        "project": "J26-SE-334",
        "status": "ONLINE",
        "desktop_studio": "/heart_studio",
        "docs": "/docs"
    }

@app.get("/api/status")
def get_status():
    """Returns connected device status and hardware bridge health."""
    dev_info = orchestrator.adb.get_device_info()
    return {
        "status": "READY",
        "device": dev_info,
        "is_simulated": dev_info["is_simulated"],
        "target_model": dev_info["target_model"],
        "storage_backend": orchestrator.store.backend,
        "active_events_count": len(orchestrator.logger.events)
    }

@app.get("/api/perturbation/telemetry")
def get_telemetry():
    """Returns real-time telemetry snapshot for dashboard charts."""
    return orchestrator.get_telemetry_snapshot()

@app.get("/api/perturbation/events")
def get_events(limit: int = 30):
    """Returns list of recorded perturbation events."""
    return {
        "total_events": len(orchestrator.logger.events),
        "events": orchestrator.logger.get_recent(limit=limit)
    }

class StressConfigPayload(BaseModel):
    name: Optional[str] = "Custom Stress Profile"
    targetModule: Optional[str] = "Checkout Service"
    cpuStress: Optional[int] = 50
    ramStress: Optional[int] = 50
    diskIo: Optional[int] = 400
    latency: Optional[int] = 800
    packetLoss: Optional[int] = 0
    dnsFailure: Optional[bool] = False
    thermalState: Optional[str] = "None"
    networkProfile: Optional[str] = "4G, Slow Wifi, 5G"
    interruptionType: Optional[str] = "None"
    interruptionFreq: Optional[int] = 2
    locale: Optional[str] = None
    localePackage: Optional[str] = None
    seed: Optional[int] = None

class FailureReportPayload(BaseModel):
    failures: List[Dict[str, Any]]

@app.post("/api/perturbation/apply")
def apply_perturbation(payload: StressConfigPayload):
    """Applies environmental stress parameters from frontend sliders."""
    config_dict = {k: v for k, v in payload.model_dump().items() if v is not None}
    try:
        telemetry = orchestrator.apply_profile(config_dict)
    except ProfileValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {
        "status": "APPLIED",
        "profile_name": payload.name,
        "chaos_score": orchestrator.calculate_chaos_score(config_dict),
        "telemetry": telemetry
    }

@app.post("/api/perturbation/profile")
def apply_preset_profile(profile_name: str):
    """Applies a preset research perturbation profile."""
    presets = {
        "Mid-Transaction Stress Test": {
            "name": "Mid-Transaction Stress Test",
            "cpuStress": 85,
            "ramStress": 75,
            "latency": 1250,
            "packetLoss": 3,
            "thermalState": "Warn",
            "networkProfile": "4G, Slow Wifi, 5G",
            "interruptionType": "Incoming Call, Low Battery"
        },
        "Subway Network Dropout": {
            "name": "Subway Network Dropout",
            "cpuStress": 50,
            "ramStress": 60,
            "latency": 2800,
            "packetLoss": 18,
            "thermalState": "None",
            "networkProfile": "Cellular Dead Zone",
            "interruptionType": "Airplane Mode Toggle"
        },
        "Extreme Resource Starvation": {
            "name": "Extreme Resource Starvation",
            "cpuStress": 95,
            "ramStress": 90,
            "latency": 800,
            "packetLoss": 1,
            "thermalState": "Critical",
            "networkProfile": "2G / EDGE",
            "interruptionType": "Low Memory Kill (LMK)"
        }
    }

    if profile_name not in presets:
        raise HTTPException(status_code=404, detail=f"Profile '{profile_name}' not found.")

    telemetry = orchestrator.apply_profile(presets[profile_name])
    return {
        "status": "APPLIED",
        "profile": presets[profile_name],
        "telemetry": telemetry
    }

@app.post("/api/perturbation/reset")
def reset_perturbations():
    """Resets all environmental stressors to nominal baseline."""
    orchestrator.reset_all()
    return {
        "status": "RESET_NOMINAL",
        "message": "All device hardware, network, and interruption stressors reverted to nominal baseline."
    }

@app.post("/api/perturbation/attribution")
def attribute_failures(payload: FailureReportPayload):
    """Correlates failure list with perturbation log and returns attribution report."""
    report = orchestrator.correlate_failures(payload.failures)
    return report

class C4SeedHandoffPayload(BaseModel):
    package_name: str = "com.android.settings"
    failures: Optional[List[Dict[str, Any]]] = None

@app.post("/api/attribution/export_c4_seed")
def export_c4_handoff_seed(payload: C4SeedHandoffPayload):
    """Generates a c4.journey/1 seed payload containing C1 perturbation_hints for Component 4."""
    failures = payload.failures or orchestrator.failures_from_monitor()
    if not failures:
        raise HTTPException(status_code=422, detail=(
            "No failure to hand over: pass `failures`, or start the app monitor and export after it observes one."))
    report = orchestrator.correlate_failures(failures)
    os.makedirs(RESULTS_DIR, exist_ok=True)
    out_seed = os.path.join(RESULTS_DIR, "c1_to_c4_seed.json")
    return orchestrator.attribution_engine.export_c4_seed(report, package_name=payload.package_name, output_path=out_seed)

@app.get("/api/perturbation/in_effect")
def get_perturbations_in_effect(at_epoch_ms: Optional[int] = None):
    """Ids of the perturbations in effect now, or at a moment. C2 sends them to C3 with each action."""
    return {"event_ids": orchestrator.event_ids_in_effect(at_epoch_ms)}

class JourneyArmPayload(BaseModel):
    journey: Dict[str, Any]
    package_name: Optional[str] = None

@app.post("/api/journeys/arm")
def arm_journey(payload: JourneyArmPayload):
    """Arms the perturbation hints of a C4 journey seed on its steps (STEP_0, STEP_1, ...)."""
    if payload.journey.get("schema_version") != "c4.journey/1":
        raise HTTPException(status_code=422, detail="Expected a c4.journey/1 document.")
    return orchestrator.arm_journey(payload.journey, payload.package_name)

class YamlParsePayload(BaseModel):
    yaml_content: str

@app.get("/api/profiles/templates")
def get_profile_templates():
    """Lists pre-configured YAML environmental stress scenario profiles."""
    templates = orchestrator.list_templates()
    return {
        "count": len(templates),
        "templates": templates
    }

@app.post("/api/profiles/apply_template/{template_name}")
def apply_profile_template(template_name: str):
    """Applies a pre-configured YAML stress scenario template."""
    template_name = os.path.basename(template_name.replace("\\", "/"))   # stay inside profiles/
    fname = template_name if template_name.endswith((".yaml", ".yml")) else f"{template_name}.yaml"
    path = os.path.join(orchestrator.profiles_dir, fname)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail=f"Template file '{fname}' not found in profiles directory.")
    telemetry = orchestrator.load_profile_file(path)
    return {
        "status": "APPLIED",
        "template": fname,
        "telemetry": telemetry
    }

@app.post("/api/profiles/parse_yaml")
def parse_yaml_profile(payload: YamlParsePayload):
    """Parses and validates a raw YAML stress profile configuration string."""
    try:
        profile = ProfileParser.parse_yaml_string(payload.yaml_content)
        return {
            "status": "VALID",
            "profile": profile,
            "chaos_score": orchestrator.calculate_chaos_score(profile)
        }
    except ProfileValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/performance_metrics")
def get_performance_metrics():
    """Returns injection latency (<100ms) and host overhead (<15%) compliance per Proposal RQ1."""
    return orchestrator.logger.get_performance_summary()

# =============================================================================
# APK UPLOAD & TARGET ENVIRONMENT STRESS TESTING ENDPOINTS
# =============================================================================

from fastapi import UploadFile, File

UPLOAD_DIR = os.path.join(os.path.dirname(__file__), "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

class LaunchAppPayload(BaseModel):
    package_name: str

class ApkStressTestPayload(BaseModel):
    package_name: str
    apk_name: Optional[str] = "app.apk"
    profile: Optional[Dict[str, Any]] = None

@app.post("/api/apk/upload")
async def upload_apk(file: UploadFile = File(...)):
    """Uploads an APK file, installs it onto Android device or simulator, and extracts package info."""
    if not file.filename.endswith(".apk"):
        raise HTTPException(status_code=400, detail="Invalid file type. Only .apk files are supported.")

    apk_name = os.path.basename(file.filename.replace("\\", "/"))   # never write outside uploads/
    file_path = os.path.join(UPLOAD_DIR, apk_name)
    contents = await file.read()
    with open(file_path, "wb") as f:
        f.write(contents)

    size_mb = round(len(contents) / (1024 * 1024), 2)
    package_name = parse_apk_metadata(file_path)["package_name"]

    # Install APK on ADB target (hardware or virtual device)
    install_res = orchestrator.adb.install_apk(file_path)
    installed = bool(install_res.get("success"))
    device = orchestrator.adb.get_device_info()

    orchestrator.logger.record("DEPLOYMENT", "APK_INSTALLED", {
        "apk_name": apk_name,
        "size_mb": size_mb,
        "package_name": package_name,
        "device": device["target_model"]
    }, status="APPLIED" if installed else "FAILED")

    return {
        "success": installed,
        "apk_name": apk_name,
        "package_name": package_name,
        "size_mb": size_mb,
        "message": install_res.get("message", ""),
        "device": device
    }

@app.get("/api/apk/list")
def list_uploaded_apks():
    """Lists all previously uploaded APK files."""
    apks = []
    if os.path.exists(UPLOAD_DIR):
        for f in os.listdir(UPLOAD_DIR):
            if f.endswith(".apk"):
                p = os.path.join(UPLOAD_DIR, f)
                apks.append({
                    "filename": f,
                    "size_mb": round(os.path.getsize(p) / (1024 * 1024), 2),
                    "package_name": parse_apk_metadata(p)["package_name"]
                })
    return {"apks": apks}

@app.post("/api/apk/launch")
def launch_target_app(payload: LaunchAppPayload):
    """Launches the target application on the device."""
    res = orchestrator.adb.launch_app(payload.package_name)
    orchestrator.logger.record("DEPLOYMENT", "APP_LAUNCHED", {"package_name": payload.package_name})
    return res

@app.post("/api/apk/stress_test")
def run_apk_stress_test(payload: ApkStressTestPayload):
    """Executes synchronized multi-factor environmental stress directly on the uploaded APK."""
    orchestrator.adb.launch_app(payload.package_name)
    profile = payload.profile or {
        "name": f"Stress Test on {payload.package_name}",
        "cpuStress": 85,
        "ramStress": 80,
        "latency": 1500,
        "packetLoss": 5,
        "thermalState": "Warn",
        "interruptionType": "Incoming Call"
    }
    telemetry = orchestrator.apply_profile(profile)
    return {
        "status": "EXECUTING_STRESS_TEST",
        "target_package": payload.package_name,
        "apk_name": payload.apk_name,
        "applied_profile": profile,
        "telemetry_snapshot": telemetry
    }

# =============================================================================
# USER AUTHENTICATION & SESSION MANAGEMENT
# =============================================================================

USERS_DB_FILE = os.path.join(os.path.dirname(__file__), "users_db.json")

def _load_users() -> Dict[str, Any]:
    if os.path.exists(USERS_DB_FILE):
        try:
            with open(USERS_DB_FILE, "r") as f:
                return json.load(f)
        except Exception:
            pass
    # Initial seed users
    initial_users = {
        "admin@heart.io": {
            "name": "System Administrator",
            "email": "admin@heart.io",
            "password": "password123",
            "role": "Lead Engineer",
            "student_id": "SYS-001",
            "affiliation": "HEART Mobile Robustness Research",
            "avatar_color": "#fb923c"
        },
        "researcher@heart.io": {
            "name": "HEART Researcher",
            "email": "researcher@heart.io",
            "password": "password123",
            "role": "Research Lead",
            "student_id": "RES-002",
            "affiliation": "J26-SE-334 Research Group",
            "avatar_color": "#38bdf8"
        },
        "examiner@sliit.lk": {
            "name": "Evaluation Examiner",
            "email": "examiner@sliit.lk",
            "password": "password123",
            "role": "Evaluation Committee",
            "student_id": "EXAM-2026",
            "affiliation": "Faculty of Computing (SLIIT)",
            "avatar_color": "#a78bfa"
        }
    }
    with open(USERS_DB_FILE, "w") as f:
        json.dump(initial_users, f, indent=2)
    return initial_users

def _save_users(users: Dict[str, Any]):
    with open(USERS_DB_FILE, "w") as f:
        json.dump(users, f, indent=2)

class LoginPayload(BaseModel):
    email: str
    password: str

class RegisterPayload(BaseModel):
    name: str
    email: str
    password: str
    role: Optional[str] = "Researcher"
    student_id: Optional[str] = "HEART-RES"

@app.post("/api/auth/login")
def login(payload: LoginPayload):
    users = _load_users()
    email = payload.email.strip().lower()
    user = users.get(email)
    if not user or user.get("password") != payload.password:
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    return {
        "status": "AUTHENTICATED",
        "token": f"heart_token_{int(time.time())}_{email.replace('@', '_')}",
        "user": {
            "name": user["name"],
            "email": user["email"],
            "role": user["role"],
            "student_id": user.get("student_id", ""),
            "affiliation": user.get("affiliation", "SLIIT Research")
        }
    }

@app.post("/api/auth/register")
def register(payload: RegisterPayload):
    users = _load_users()
    email = payload.email.strip().lower()
    if email in users:
        raise HTTPException(status_code=400, detail="Account with this email already exists.")
    new_user = {
        "name": payload.name.strip(),
        "email": email,
        "password": payload.password,
        "role": payload.role or "Researcher",
        "student_id": payload.student_id or "HEART-RES",
        "affiliation": "Software Systems & Technologies (SLIIT)",
        "avatar_color": "#fb923c"
    }
    users[email] = new_user
    _save_users(users)
    return {
        "status": "REGISTERED",
        "token": f"heart_token_{int(time.time())}_{email.replace('@', '_')}",
        "user": {
            "name": new_user["name"],
            "email": new_user["email"],
            "role": new_user["role"],
            "student_id": new_user["student_id"],
            "affiliation": new_user["affiliation"]
        }
    }

@app.get("/api/auth/users")
def get_demo_users():
    users = _load_users()
    return {
        "users": [
            {
                "name": u["name"],
                "email": u["email"],
                "role": u["role"],
                "student_id": u.get("student_id", "")
            }
            for u in users.values()
        ]
    }

# =============================================================================
# ATTRIBUTION REPORT & EXECUTION HISTORY
# =============================================================================

@app.get("/api/attribution/report")
def get_latest_attribution_report():
    """Returns the latest persisted failure attribution report."""
    report_path = os.path.join(DATA_DIR, "environment_failure_attribution.json")
    if os.path.exists(report_path):
        try:
            with open(report_path, "r") as f:
                return json.load(f)
        except Exception:
            pass
    # Generate fresh fallback from current logs
    return orchestrator.correlate_failures([])

@app.get("/api/executions/history")
def get_execution_history():
    """Profile applications, installs and launches recorded in this session, as logged."""
    runs = []
    for idx, e in enumerate(orchestrator.logger.get_events()):
        if e["action"] in ("PROFILE_APPLIED", "APK_INSTALLED", "APP_LAUNCHED"):
            params = e["parameters"]
            runs.append({
                "id": f"EVT-{idx}",
                "action": e["action"],
                "profile": params.get("profile_name"),
                "app": params.get("package_name") or params.get("apk_name"),
                "status": e["status"],
                "chaos_score": params.get("chaos_score"),
                "injection_latency_ms": e["injection_latency_ms"],
                "date": e["timestamp"],
            })
    device = orchestrator.adb.device_id if not orchestrator.adb.is_simulated else None
    return {"device": device, "is_simulated": orchestrator.adb.is_simulated, "runs": runs[-50:]}

# =============================================================================
# STRESS SCENARIOS & AUDIT ENDPOINTS
# =============================================================================

# Runnable scenarios. `expected_failure` is the hypothesis the scenario tests, not a recorded result.
RUNNABLE_SCENARIOS = [
    {
        "id": "SCN-ANKI-01",
        "app_name": "AnkiDroid Flashcards",
        "package": "com.ichi2.anki",
        "bug_type": "SQLITE_DISK_LOCK",
        "trigger": "BATTERY_CRITICAL_DROP",
        "stress_params": {"battery_level": 3, "unplugged": True},
        "description": "Critical battery and battery saver while the flashcard database is in use.",
        "expected_failure": "SQLiteDatabaseLockedException",
        "mitigation": "Wrap flashcard writes in atomic transactions with battery-aware checkpointing."
    },
    {
        "id": "SCN-K9-02",
        "app_name": "K-9 Mail Client",
        "package": "com.fsck.k9",
        "bug_type": "SOCKET_TIMEOUT",
        "trigger": "NETWORK_THROTTLE_2G",
        "stress_params": {"latency_ms": 1850, "packet_loss": 8, "bandwidth": "edge"},
        "description": "Mail synchronisation over a slow, lossy 2G link.",
        "expected_failure": "SocketTimeoutException",
        "mitigation": "Use exponential backoff and keep socket timeouts away from cache serialisation."
    },
    {
        "id": "SCN-ANTENNA-03",
        "app_name": "AntennaPod Podcast Manager",
        "package": "de.danoeh.antennapod",
        "bug_type": "AUDIO_FOCUS_DEADLOCK",
        "trigger": "INCOMING_GSM_CALL",
        "stress_params": {"phone_number": "15550192831"},
        "description": "Incoming call takes the audio focus away from playback.",
        "expected_failure": "IllegalStateException",
        "mitigation": "Pause playback asynchronously on AUDIOFOCUS_LOSS_TRANSIENT."
    },
    {
        "id": "SCN-OPENTRACKS-04",
        "app_name": "OpenTracks Sport Tracker",
        "package": "de.dennisguse.opentracks",
        "bug_type": "LMK_KILL",
        "trigger": "RAM_PRESSURE",
        "stress_params": {"ram_stress": 88},
        "description": "Real memory pressure while the tracking service holds unsaved locations.",
        "expected_failure": "Process killed by the low-memory killer",
        "mitigation": "Persist location fixes to SQLite before releasing memory on trim events."
    },
    {
        "id": "SCN-LIBRE-05",
        "app_name": "LibreTube",
        "package": "com.github.libretube",
        "bug_type": "ANR_THREAD_STARVATION",
        "trigger": "THERMAL_STATUS_CRITICAL",
        "stress_params": {"thermal_level": 4, "cpu_stress": 92},
        "description": "Critical thermal status together with CPU starvation.",
        "expected_failure": "ANR",
        "mitigation": "Reduce background work when ThermalService reports STATUS_CRITICAL."
    }
]
SCENARIO_PROVENANCE = ("Stress scenarios written for HEART C1: hypotheses to run, not recorded results, and not "
                       "part of the Themis benchmark.")

@app.get("/api/scenarios")
@app.get("/api/themis/benchmarks", deprecated=True)
def get_stress_scenarios(full: bool = False):
    """Lists C1's stress scenarios (`full=true`: every app/stressor pair, including those with no runner)."""
    items = STRESS_SCENARIOS if full else RUNNABLE_SCENARIOS
    return {
        "provenance": SCENARIO_PROVENANCE,
        "count": len(items),
        "scenario_count": len(STRESS_SCENARIOS),
        "fdroid_corpus_count": len(FDROID_CORPUS_25),
        "benchmarks": items
    }

@app.post("/api/scenarios/{scenario_id}/run")
@app.post("/api/themis/reproduce/{scenario_id}", deprecated=True)
def run_stress_scenario(scenario_id: str):
    """Runs a scenario on the attached device (about 1 minute) and reports the failures really observed."""
    wanted = scenario_id.replace("THEMIS-", "SCN-", 1)
    scenario = next((b for b in RUNNABLE_SCENARIOS if b["id"] == wanted), None)
    if not scenario:
        raise HTTPException(status_code=404, detail=f"Scenario '{scenario_id}' not found.")
    run = orchestrator.run_stress_scenario(scenario["package"], scenario["stress_params"])
    orchestrator.logger.record("ORCHESTRATOR", "STRESS_SCENARIO_RUN", {
        "scenario_id": scenario["id"], "package": scenario["package"], "outcome": run["outcome"],
        "failures": len(run["failures"]),
    }, status="OBSERVED")
    return {
        "status": run["outcome"],
        "bug_id": scenario["id"],
        **{k: scenario[k] for k in ("app_name", "package", "bug_type", "trigger", "description",
                                    "expected_failure", "mitigation")},
        "observed_failures": run["failures"],
        "attribution": run["attribution"],
        "injection_latency_ms": run["injection_latency_ms"],
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S")
    }

def _read_result(name: str) -> Optional[Dict[str, Any]]:
    try:
        with open(os.path.join(RESULTS_DIR, name), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None

@app.get("/api/audit/report")
def get_academic_audit_report():
    """Compliance report built from this session's event log and the saved live-device measurements.

    A verdict is null when nothing was measured.
    """
    perf = orchestrator.logger.get_performance_summary()
    events = orchestrator.logger.get_recent(limit=20)
    dev_info = orchestrator.adb.get_device_info()
    simulated = dev_info["is_simulated"]
    samples = perf.get("injection_events_count", 0)
    measured = samples > 0 and not simulated   # a simulated injection has no real latency
    live, overhead = _read_result("live_verification_report.json"), _read_result("overhead_report.json")

    return {
        "project_metadata": {
            "project_id": "J26-SE-334",
            "system_name": "Context-Aware Environmental Perturbation Engine",
            "framework": "HEART: Human Behavior-Aware Robustness Testing Framework",
            "version": app.version,
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")
        },
        "target_environment": {
            "adb_status": "SIMULATED" if simulated else "CONNECTED",
            "target_model": dev_info["target_model"],
            "connection_endpoint": None if simulated else dev_info["device_id"],
            "is_simulated_fallback": simulated
        },
        "rq1_empirical_compliance": {
            "injection_latency": {
                "mean_ms": perf["avg_injection_latency_ms"] if measured else None,
                "max_ms": perf.get("max_injection_latency_ms") if measured else None,
                "sample_count": samples if measured else 0,
                "within_target_pct": perf["latency_compliance_rate"] if measured else None,
                "constraint_rule": "< 100ms",
                "compliance_verdict": (perf["avg_injection_latency_ms"] < 100.0) if measured else None
            },
            "host_overhead": {
                "cpu_overhead_avg_pct": perf["avg_host_cpu_overhead"] if samples else None,
                "ram_overhead_avg_pct": perf.get("avg_host_mem_overhead") if samples else None,
                "constraint_rule": "< 15% host resource utilization",
                "compliance_verdict": perf["overhead_compliant"] if samples else None
            }
        },
        "saved_live_measurements": {
            "feature_verification": {k: live.get(k) for k in ("timestamp", "device", "model", "passed", "total")} if live else None,
            "overhead": {
                "timestamp": overhead.get("timestamp"),
                "injection_dispatch": overhead.get("injection_dispatch"),
                "verdict": overhead.get("verdict"),
            } if overhead else None,
        },
        "events_summary": {
            "total_recorded_events": len(orchestrator.logger.events),
            "recent_events": events
        }
    }

# =============================================================================
# DIRECT INDIVIDUAL STRESSOR ENDPOINTS FOR DESKTOP STUDIO
# =============================================================================

class CpuStressorPayload(BaseModel):
    cpu_pct: int = 75

class RamStressorPayload(BaseModel):
    ram_pct: int = 80
    trim_level: Optional[str] = "RUNNING_LOW"
    package: Optional[str] = None

class ThermalStressorPayload(BaseModel):
    state: str = "Warn"

class BatteryStressorPayload(BaseModel):
    level: int = 4
    unplugged: bool = True

class LatencyStressorPayload(BaseModel):
    latency_ms: int = 1450

class PacketLossStressorPayload(BaseModel):
    packet_loss_pct: int = 8

class NetworkProfilePayload(BaseModel):
    profile: str = "edge"

class DnsFailPayload(BaseModel):
    enabled: bool = True

class HandoverPayload(BaseModel):
    handoff_type: str = "wifi_to_cellular"

class CallPayload(BaseModel):
    number: str = "15550192831"
    action: Optional[str] = "ring"

class SmsPayload(BaseModel):
    sender: str = "15550192831"
    message: str = "Your OTP verification code is 492019."

class LifecyclePayload(BaseModel):
    action: str = "background"
    duration_sec: float = 3.0
    package_name: Optional[str] = None

class DozePayload(BaseModel):
    enabled: bool = True

class OrientationPayload(BaseModel):
    mode: str = "portrait"

class DarkModePayload(BaseModel):
    enabled: bool = True

class FontScalePayload(BaseModel):
    scale: float = 1.3

class InterruptionSchedulePayload(BaseModel):
    kinds: Optional[List[str]] = None          # call, sms, background, trim, battery, airplane
    interruption_type: Optional[str] = None    # or a profile-style type, e.g. "Incoming Call, Low Battery"
    per_minute: float = 2.0
    package_name: Optional[str] = None
    pattern: str = "uniform"                   # uniform | poisson
    seed: Optional[int] = None
    duration_sec: Optional[float] = None

class LocalePayload(BaseModel):
    locale: str = "ar-EG"
    package_name: Optional[str] = None

class BrightnessPayload(BaseModel):
    level: int = 20

class GpsPayload(BaseModel):
    lat: float = 6.9271
    lon: float = 79.8612

class TimelinePayload(BaseModel):
    profile: Dict[str, Any]

class StepPayload(BaseModel):
    step: str = "MID_TRANSACTION"
    context: Optional[Dict[str, Any]] = None

class ArmProfilePayload(BaseModel):
    profile: Dict[str, Any]

class MonitorStartPayload(BaseModel):
    package: str
    interval_sec: float = 2.0

class SignalsPayload(BaseModel):
    fps: float = 24.0
    latency_ms: float = 1850.0
    cpu_pct: float = 75.0

def _require_applied(ok: Any) -> None:
    """422 when the device refused the perturbation, instead of answering APPLIED."""
    if ok is False:
        last = orchestrator.logger.events[-1] if orchestrator.logger.events else {}
        raise HTTPException(status_code=422, detail=(
            (last.get("parameters") or {}).get("error") or "The device did not apply this perturbation."))

@app.post("/api/stressor/hardware/cpu")
def set_cpu_stressor(payload: CpuStressorPayload):
    t0 = time.time()
    orchestrator.system.set_cpu_load(payload.cpu_pct)
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "APPLIED", "cpu_pct": payload.cpu_pct, "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/hardware/ram")
def set_ram_stressor(payload: RamStressorPayload):
    t0 = time.time()
    orchestrator.system.set_ram_pressure(payload.ram_pct, payload.package, trim_level=payload.trim_level)
    elapsed = round((time.time() - t0) * 1000, 2)
    applied_level = orchestrator.system.normalize_trim_level(payload.trim_level)
    return {
        "status": "APPLIED",
        "ram_pct": payload.ram_pct,
        "trim_level": applied_level or payload.trim_level,
        "allocated_mb": orchestrator.system.current_state.get("ram_held_mb"),
        "latency_ms": elapsed,
        "rq1_pass": elapsed < 100.0,
    }

@app.post("/api/stressor/hardware/thermal")
def set_thermal_stressor(payload: ThermalStressorPayload):
    t0 = time.time()
    orchestrator.system.set_thermal_state(payload.state)
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "APPLIED", "thermal_state": payload.state, "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/hardware/battery")
def set_battery_stressor(payload: BatteryStressorPayload):
    t0 = time.time()
    orchestrator.system.set_battery(payload.level, payload.unplugged)
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "APPLIED", "level": payload.level, "unplugged": payload.unplugged, "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/network/latency")
def set_network_latency(payload: LatencyStressorPayload):
    t0 = time.time()
    _require_applied(orchestrator.network.inject_latency(payload.latency_ms))
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "APPLIED", "latency_ms": payload.latency_ms, "injection_latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/network/packet_loss")
def set_network_packet_loss(payload: PacketLossStressorPayload):
    t0 = time.time()
    _require_applied(orchestrator.network.inject_packet_loss(payload.packet_loss_pct))
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "APPLIED", "packet_loss_pct": payload.packet_loss_pct, "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/network/profile")
def set_network_profile(payload: NetworkProfilePayload):
    t0 = time.time()
    prof = payload.profile.lower()
    if prof == "offline":
        orchestrator.network.set_mode("offline")
    else:
        _require_applied(orchestrator.network.set_bandwidth_profile(prof))
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "APPLIED", "profile": payload.profile, "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/network/dns_fail")
def set_network_dns(payload: DnsFailPayload):
    t0 = time.time()
    _require_applied(orchestrator.network.simulate_dns_failure(payload.enabled))
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "APPLIED", "dns_failure": payload.enabled, "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/network/handoff")
def set_network_handoff(payload: HandoverPayload):
    t0 = time.time()
    if "wifi" in payload.handoff_type:
        orchestrator.network.simulate_handover("wifi_only", "data_only", 0.5)
    else:
        orchestrator.network.simulate_handover("data_only", "wifi_only", 0.5)
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "APPLIED", "handoff": payload.handoff_type, "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/interruption/schedule")
def start_interruption_schedule(payload: InterruptionSchedulePayload):
    """interruptionFreq: fires per_minute interruptions repeatedly until stopped, reset or duration_sec."""
    kinds = payload.kinds or payload.interruption_type or "call"
    state = orchestrator.interruption.start_interruption_schedule(
        kinds, payload.per_minute, payload.package_name, payload.pattern, payload.seed, payload.duration_sec)
    if not state.get("running"):
        last = orchestrator.logger.events[-1] if orchestrator.logger.events else {}
        raise HTTPException(status_code=422, detail=(last.get("parameters") or {}).get("error", "schedule not started"))
    return {"status": "SCHEDULED", **state}

@app.post("/api/stressor/interruption/schedule/stop")
def stop_interruption_schedule():
    return {"status": "STOPPED", **orchestrator.interruption.stop_interruption_schedule()}

@app.get("/api/stressor/interruption/schedule")
def get_interruption_schedule():
    return orchestrator.interruption.get_interruption_schedule()

@app.post("/api/stressor/interruption/call")
def set_interruption_call(payload: CallPayload):
    t0 = time.time()
    orchestrator.interruption.trigger_incoming_call(payload.number)
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "RINGING", "number": payload.number, "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/interruption/call_accept")
def accept_interruption_call():
    t0 = time.time()
    _require_applied(orchestrator.interruption.accept_call())
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "ACCEPTED", "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/interruption/call_dismiss")
def dismiss_interruption_call():
    t0 = time.time()
    orchestrator.interruption.dismiss_call()
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "TERMINATED", "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/interruption/sms")
def send_interruption_sms(payload: SmsPayload):
    t0 = time.time()
    orchestrator.interruption.send_sms_banner(payload.message, payload.sender)
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "SENT", "sender": payload.sender, "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/interruption/lifecycle")
def set_interruption_lifecycle(payload: LifecyclePayload):
    t0 = time.time()
    _require_applied(orchestrator.interruption.background_app(payload.duration_sec, payload.package_name))
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "LIFECYCLE_EXECUTED", "duration_sec": payload.duration_sec, "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/interruption/doze")
def set_interruption_doze(payload: DozePayload):
    t0 = time.time()
    orchestrator.interruption.trigger_doze_mode(payload.enabled)
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "APPLIED", "doze_enabled": payload.enabled, "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/context/orientation")
def set_context_orientation(payload: OrientationPayload):
    t0 = time.time()
    _require_applied(orchestrator.context.set_orientation(payload.mode))
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "APPLIED", "orientation": payload.mode, "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/context/dark_mode")
def set_context_dark_mode(payload: DarkModePayload):
    t0 = time.time()
    _require_applied(orchestrator.context.set_dark_mode(payload.enabled))
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "APPLIED", "dark_mode": payload.enabled, "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/context/font_scale")
def set_context_font_scale(payload: FontScalePayload):
    t0 = time.time()
    _require_applied(orchestrator.context.set_font_scale(payload.scale))
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "APPLIED", "font_scale": payload.scale, "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/context/brightness")
def set_context_brightness(payload: BrightnessPayload):
    t0 = time.time()
    _require_applied(orchestrator.context.set_brightness(payload.level))
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "APPLIED", "brightness": max(0, min(255, int(payload.level))), "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/context/locale")
def set_context_locale(payload: LocalePayload):
    """Switches device locale (Android 16+) or one app's locale (package_name, Android 13+)."""
    t0 = time.time()
    ok = orchestrator.context.set_locale(payload.locale, payload.package_name)
    elapsed = round((time.time() - t0) * 1000, 2)
    if not ok:
        raise HTTPException(status_code=422, detail=(
            f"Locale '{payload.locale}' was not applied. Use a BCP 47 tag; device-wide changes need "
            "Android 16+, otherwise pass package_name (Android 13+)."))
    return {"status": "APPLIED", "locale": payload.locale, "package_name": payload.package_name,
            "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/stressor/context/gps")
def set_context_gps(payload: GpsPayload):
    t0 = time.time()
    _require_applied(orchestrator.context.set_gps_location(payload.lat, payload.lon))
    elapsed = round((time.time() - t0) * 1000, 2)
    return {"status": "APPLIED", "latitude": payload.lat, "longitude": payload.lon, "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/scheduler/run_timeline")
async def run_scheduler_timeline(payload: TimelinePayload):
    """Compiles a YAML/JSON stress profile into an executable asyncio timeline and dispatches it."""
    try:
        timeline = ProfileParser.compile_timeline(payload.profile)
    except ProfileValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    dispatched = await orchestrator.scheduler.schedule_timeline(
        timeline,
        action_registry=orchestrator.get_action_registry(),
    )
    return {
        "status": "TIMELINE_COMPLETED",
        "steps_executed": len(dispatched),
        "dispatched": dispatched,
    }

@app.post("/api/scheduler/arm")
def arm_scheduler_profile(payload: ArmProfilePayload):
    """FR-C1-05: binds a profile's step-tagged actions to named test steps (fired by trigger_step)."""
    try:
        result = orchestrator.arm_profile(payload.profile)
    except ProfileValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"status": "ARMED", **result}

@app.get("/api/scheduler/armed")
def get_armed_steps():
    return {"armed_steps": orchestrator.scheduler.armed_steps()}

@app.post("/api/scheduler/trigger_step")
def trigger_scheduler_step(payload: StepPayload):
    t0 = time.time()
    step_key = payload.step.upper()
    # Steps armed from a profile (POST /api/scheduler/arm) take precedence over the built-in demo presets.
    if step_key in orchestrator.scheduler.stage_hooks:
        fired = orchestrator.trigger_step(step_key, payload.context)
        elapsed = round((time.time() - t0) * 1000, 2)
        return {"status": "STEP_FIRED", "step": step_key, "source": "armed_profile", "fired": fired["fired"],
                "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}
    if step_key == "MID_TRANSACTION":
        orchestrator.system.set_cpu_load(85)
        orchestrator.network.inject_latency(1250)
        orchestrator.network.set_bandwidth_profile("edge")
    elif step_key == "AUTH_LOGIN":
        orchestrator.network.inject_latency(2200)
        orchestrator.network.inject_packet_loss(10)
    elif step_key == "CATALOG_BROWSE":
        orchestrator.system.set_ram_pressure(80)
    elif step_key == "ASYNC_WAIT":
        orchestrator.interruption.trigger_incoming_call("15550192831")
    elif step_key == "CHECKOUT_PAYMENT":
        orchestrator.system.set_battery(3, unplugged=True)

    elapsed = round((time.time() - t0) * 1000, 2)
    orchestrator.logger.record("SCHEDULER", "STEP_HOOK_FIRED", {"step": step_key, "elapsed_ms": elapsed, "source": "builtin_preset"})
    return {"status": "STEP_FIRED", "step": step_key, "source": "builtin_preset", "latency_ms": elapsed, "rq1_pass": elapsed < 100.0}

@app.post("/api/scheduler/evaluate_signals")
def evaluate_runtime_signals(payload: SignalsPayload):
    escalated = orchestrator.evaluate_signals({"fps": payload.fps, "latency_ms": payload.latency_ms, "cpu_pct": payload.cpu_pct})
    return {
        "status": "EVALUATED",
        "fps": payload.fps,
        "latency_ms": payload.latency_ms,
        "escalated": escalated,
        "active_escalations": orchestrator.scheduler.active_escalations
    }

@app.get("/api/telemetry/app")
def get_app_runtime_telemetry(package: Optional[str] = None):
    """Samples live Android app responsiveness telemetry (FR-C1-07): gfxinfo FPS, jank, p95 UI delay & logcat errors."""
    return orchestrator.sample_app_telemetry(package_name=package)

@app.post("/api/telemetry/monitor/start")
def start_app_monitor(payload: MonitorStartPayload):
    """FR-C1-07: samples the app every interval (min 2 s, FR-C1-08) into the environment timeline for C2/C3."""
    return orchestrator.start_app_monitor(payload.package, payload.interval_sec)

@app.post("/api/telemetry/monitor/stop")
def stop_app_monitor():
    return orchestrator.stop_app_monitor()

@app.get("/api/telemetry/monitor")
def get_app_monitor(limit: int = 60):
    """Latest windowed app-response sample plus recent history (poll this from C2/C3)."""
    return orchestrator.get_app_monitor(limit=limit)

@app.post("/api/attribution/from_monitor")
def attribute_monitor_failures():
    """Attributes failures the app monitor observed (ANR, dead process, fatal errors) to stressors."""
    failures = orchestrator.failures_from_monitor()
    if not failures:
        return {"total_failures_analyzed": 0, "attributed_failures_count": 0, "attributions": []}
    return orchestrator.correlate_failures(failures)

@app.get("/api/research/benchmark_data")
def get_research_benchmark_data():
    # Only measured data is served: no placeholder numbers that could be mistaken for results.
    res_path = os.path.join(RESULTS_DIR, "experiment_results.json")
    if not os.path.exists(res_path):
        raise HTTPException(status_code=404, detail=(
            "No benchmark results yet. Run run_corpus_benchmark.py or "
            "experiment_perturbation_impact.py to generate results/experiment_results.json."))
    try:
        with open(res_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=500, detail=f"experiment_results.json is unreadable: {exc}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="127.0.0.1", port=8001, reload=True)


