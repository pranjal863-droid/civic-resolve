import os
import json
import uuid
import datetime
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("Civic Resolve MCP Server")

DB_FILE = "complaints.db"

def _load_db() -> dict:
    if os.path.exists(DB_FILE):
        try:
            with open(DB_FILE, "r") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def _save_db(data: dict):
    with open(DB_FILE, "w") as f:
        json.dump(data, f, indent=2)

@mcp.tool()
def get_authority_directory(department_name: str) -> str:
    """Get the contact information and submission details for a specific local department.
    
    Args:
        department_name: Name of the department (e.g. Sanitation, Public Works, Water, Traffic, Police).
    """
    directory = {
        "sanitation": {
            "name": "Department of Sanitation & Waste Management",
            "email": "sanitation@cityhall.gov",
            "phone": "555-0199",
            "requirements": "Photo evidence of garbage/dumping, location details, duration of issue."
        },
        "public works": {
            "name": "Department of Public Works (Infrastructure & Roads)",
            "email": "publicworks@cityhall.gov",
            "phone": "555-0122",
            "requirements": "Exact street address or GPS coordinates, photos of potholes/broken roads."
        },
        "water": {
            "name": "Water & Sewage Authority",
            "email": "water.utility@cityhall.gov",
            "phone": "555-0144",
            "requirements": "Account number (if utility related), address of leak, rate of leakage estimate."
        },
        "traffic": {
            "name": "Traffic & Streetlight Department",
            "email": "traffic.safety@cityhall.gov",
            "phone": "555-0177",
            "requirements": "Pole number for streetlights, nearest cross streets, description of hazard."
        },
        "police": {
            "name": "Community Safety & Non-Emergency Department",
            "email": "safety.reports@cityhall.gov",
            "phone": "555-0111",
            "requirements": "Description of safety concern, times of occurrence, photo/video if safe to capture."
        }
    }
    
    dep_lower = department_name.lower()
    for key, value in directory.items():
        if key in dep_lower or dep_lower in key:
            return json.dumps(value, indent=2)
            
    # Default fallback
    return json.dumps({
        "name": f"City Hall - General Relations ({department_name})",
        "email": "civic.reports@cityhall.gov",
        "phone": "555-0100",
        "requirements": "Description of issue, location, and photos if available."
    }, indent=2)

@mcp.tool()
def log_civic_complaint(category: str, authority: str, subject: str, body: str) -> str:
    """Log a new civic complaint into the municipal database to get a tracking ID.
    
    Args:
        category: The category of the issue (e.g., Sanitation, Roads, Water, Safety, Utilities).
        authority: The local authority name.
        subject: The subject of the complaint.
        body: The complete letter body of the complaint.
    """
    db = _load_db()
    tracking_id = f"CIV-{uuid.uuid4().hex[:8].upper()}"
    
    db[tracking_id] = {
        "tracking_id": tracking_id,
        "category": category,
        "authority": authority,
        "subject": subject,
        "body": body,
        "status": "Submitted",
        "created_at": datetime.datetime.now().isoformat(),
        "updates": [
            {
                "timestamp": datetime.datetime.now().isoformat(),
                "status": "Submitted",
                "notes": "Complaint logged in municipal tracking system."
            }
        ]
    }
    
    _save_db(db)
    return json.dumps({
        "status": "success",
        "tracking_id": tracking_id,
        "message": "Civic complaint logged successfully. Citizen can track progress using this ID."
    }, indent=2)

@mcp.tool()
def get_complaint_status(tracking_id: str) -> str:
    """Check the current status and update history of a logged complaint.
    
    Args:
        tracking_id: The unique complaint tracking ID (e.g., CIV-A1B2C3D4).
    """
    db = _load_db()
    if tracking_id not in db:
        return json.dumps({
            "status": "error",
            "message": f"Complaint with tracking ID {tracking_id} not found."
        }, indent=2)
        
    complaint = db[tracking_id]
    created_time = datetime.datetime.fromisoformat(complaint["created_at"])
    now = datetime.datetime.now()
    diff_minutes = (now - created_time).total_seconds() / 60.0
    
    # Auto-advance status if some time has passed since submission
    if diff_minutes > 5 and complaint["status"] == "Submitted":
        complaint["status"] = "Under Review"
        complaint["updates"].append({
            "timestamp": now.isoformat(),
            "status": "Under Review",
            "notes": "Assigned to department inspector."
        })
        db[tracking_id] = complaint
        _save_db(db)
        
    return json.dumps(complaint, indent=2)

@mcp.tool()
def get_community_trends() -> str:
    """Retrieve statistical trends of all logged community problems to help officials set priorities."""
    db = _load_db()
    if not db:
        return "No complaints logged in the database yet."
        
    total_complaints = len(db)
    category_counts = {}
    status_counts = {}
    authority_counts = {}
    
    for item in db.values():
        cat = item["category"]
        stat = item["status"]
        auth = item["authority"]
        
        category_counts[cat] = category_counts.get(cat, 0) + 1
        status_counts[stat] = status_counts.get(stat, 0) + 1
        authority_counts[auth] = authority_counts.get(auth, 0) + 1
        
    trends = {
        "summary": {
            "total_logged_complaints": total_complaints,
            "reporting_period": "Last 30 Days (Simulated)"
        },
        "by_category": category_counts,
        "by_status": status_counts,
        "by_authority": authority_counts
    }
    return json.dumps(trends, indent=2)

if __name__ == "__main__":
    mcp.run()
