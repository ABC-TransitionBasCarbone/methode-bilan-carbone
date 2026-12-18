# Serveur MCP — méthode Bilan Carbone®

Serveur [MCP](https://modelcontextprotocol.io) (stdio) exposant les pages markdown de la méthode à un agent IA.

## Tools

- `search_method` — recherche un texte (insensible à la casse et aux accents) dans toutes les pages, retourne `fichier:ligne: extrait`.
- `read_method` — lit une page par chemin relatif (ex. `4-comptabilisation/README.md`) ; sans argument, liste toutes les pages.

## Utilisation

Nécessite Node ≥ 24 (exécution TypeScript native, sans build).

```bash
cd mcp
npm install
npm start
```

Le serveur est déclaré pour VS Code / Copilot dans [`.vscode/mcp.json`](../.vscode/mcp.json).
