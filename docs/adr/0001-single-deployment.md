# Single deployment with persistent local data

OwnChat is designed for individual installations, each hosting a single configured AI. A single Docker container serves the frontend and backend on the same origin. SQLite stores application settings and accounts, while a persistent data volume allows the configuration and knowledge base to survive container replacement. This design reduces deployment prerequisites and avoids requiring a separate database service or multi-tenant management for a personal AI.
