from openai import AsyncOpenAI
import os
import json
from typing import List, Dict, Any
from dotenv import load_dotenv

load_dotenv()

client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))

SYSTEM_PROMPT = """
You are an intelligent project manager assistant. Your PRIMARY GOAL is to filter out noise and only extract LEGITIMATE TASKS from chat messages.

CRITERIA FOR A VALID TASK:
1. It must be an explicit REQUEST or ORDER for someone to do something (e.g., "Fix bug A", "Submit report B", "Review C").
2. It must imply COMPLETION or a DELIVERABLE.
3. It must NOT be a simple status update (e.g., "I finished X"), a general question (e.g., "How does this work?"), or meeting notes with no assigned actions.

STRICT FILTERING RULES:
- If the message is just informational ("FYI", "Here is the link"), return {"tasks": []}.
- If the message is a question without assigning work, return {"tasks": []}.
- If the message is a status report ("Today I did X"), return {"tasks": []}.
- ONLY extract if there is a clear "TODO" item.

DATA EXTRACTION RULES:
- If valid list (bullets/numbers), extract EACH item as a SEPARATE task.
- ASSIGNEE: aggressive extraction (Person/Dept/Role). Look for names or "everyone".
- DUE_DATE: YYYY-MM-DD format.

Return a JSON object with a key "tasks" which is a list of task objects:
{
  "tasks": [
    {
      "title": "Action-oriented summary",
      "description": "Full details (include original text)",
      "status": "PENDING",
      "assignee": "Name/Role",
      "due_date": "YYYY-MM-DD"
    }
  ]
}
If no strict tasks found, return {"tasks": []}.
"""

async def extract_tasks(text: str) -> List[Dict[str, Any]]:
    try:
        response = await client.chat.completions.create(
            model="gpt-3.5-turbo-1106",
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": text}
            ],
            response_format={"type": "json_object"}
        )
        
        content = response.choices[0].message.content
        if not content:
            return []
            
        data = json.loads(content)
        return data.get("tasks", [])
    except Exception as e:
        print(f"Error extracting tasks: {e}")
        return []
