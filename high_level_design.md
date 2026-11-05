# High Level Design - Telegram Task Ingress

## Overview
The **Telegram Task Ingress** system is a tool designed to automatically capture actionable tasks from Telegram group chats. It uses **Telethon** to act as a user client, allowing it to read messages from any group the user is a member of. These messages are processed by **OpenAI (ChatGPT)** to extract structured tasks, which are then stored in a database and exposed via a local web interface.

## Architecture Diagram

```mermaid
graph TD
    subgraph "External Services"
        TG[Telegram API]
        AI[OpenAI API]
    end

    subgraph "Backend Python FastAPI"
        TC[Telegram Client Service]
        AIS["AI Service"]
        API["FastAPI Server"]
        DB[("SQLite Database")]
        
        TC --"1. Listen (New Message)"--> TG
        TC --"2. Text"--> AIS
        AIS --"3. Extract Tasks"--> AI
        AIS --"4. Structured Tasks"--> DB
        API --"Query"--> DB
    end

    subgraph "Frontend (React)"
        UI[React Dashboard]
        UI --"5. Poll/Get Tasks"--> API
    end
```

## Components

### 1. Telegram Client Service (Backend)
- **Role**: Ingress.
- **Tech**: `Telethon` (Python).
- **Function**:
    - Authenticates as the **User** (requires Phone Number + 2FA).
    - Maintains a persistent connection to Telegram servers.
    - Listens for `events.NewMessage` from configured `CHAT_IDs`.
    - Filters out irrelevant messages (e.g., bot commands, own messages if configured).

### 2. AI Service (Backend)
- **Role**: Intelligence / Processing.
- **Tech**: `openai` client.
- **Function**:
    - Receives raw message text.
    - Constructs a prompt: *"Identify and extract tasks from the following message..."*.
    - Uses OpenAI JSON mode to return a structured list of tasks (Title, Description, Due Date, Assignee).

### 3. Data Storage (Backend)
- **Role**: Persistence.
- **Tech**: `SQLite` (via `SQLAlchemy`).
- **Schema**:
    - `tasks`:
        - `id`: UUID
        - `original_message_id`: Integer
        - `chat_id`: Integer
        - `sender`: String
        - `title`: String
        - `description`: Text
        - `status`: Enum (PENDING, DONE)
        - `created_at`: Timestamp

### 4. API Layer (Backend)
- **Role**: Interface.
- **Tech**: `FastAPI`.
- **Endpoints**:
    - `GET /api/tasks`: Retrieve tasks (support filtering/sorting).
    - `GET /api/status`: Check if Telegram client is connected.

### 5. Frontend Dashboard
- **Role**: User Interface.
- **Tech**: React, Tailwind CSS.
- **Features**:
    - **Task List**: Displays cards for each extracted task.
    - **Status Indicator**: Shows if the backend is connected to Telegram.
    - **Live Updates**: Polls the API every X seconds to show new tasks.

## Data Flow
1.  **Ingest**: User sends a message in a Telegram project group: *"@Nam please fix the login bug by Friday."*
2.  **Capture**: Telethon listener catches the message.
3.  **Process**: Backend sends text to OpenAI.
4.  **Extract**: OpenAI returns: `{ "title": "Fix login bug", "assignee": "Nam", "due": "Friday" }`.
5.  **Store**: Task is saved to SQLite `tasks` table.
6.  **Display**: Frontend polls `/api/tasks` and renders the new task card.
