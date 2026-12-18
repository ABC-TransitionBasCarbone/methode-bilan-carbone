#!/usr/bin/env node
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { readFile, readdir } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";

// Racine du repo : mcp/src/index.ts -> ../../
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const IGNORED_DIRS = new Set([".git", ".gitbook", ".github", "mcp", "node_modules", "scripts"]);

async function listMarkdownFiles(dir: string = ROOT): Promise<string[]> {
  const entries = await readdir(dir, { withFileTypes: true });
  const files: string[] = [];
  for (const entry of entries) {
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (!IGNORED_DIRS.has(entry.name)) {
        files.push(...(await listMarkdownFiles(fullPath)));
      }
    } else if (entry.name.endsWith(".md")) {
      files.push(fullPath);
    }
  }
  return files.sort();
}

// Normalisation insensible à la casse, aux accents et au type d'apostrophe
function normalize(text: string): string {
  return text
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[’‘]/g, "'")
    .toLowerCase();
}

const server = new McpServer({ name: "methode-bilan-carbone", version: "1.0.0" });

server.registerTool(
  "search_method",
  {
    title: "Rechercher dans la méthode Bilan Carbone®",
    description:
      "Recherche un texte (insensible à la casse et aux accents) dans toutes les pages markdown de la méthode. " +
      "Retourne les fichiers et lignes correspondants, à lire ensuite avec read_method.",
    inputSchema: {
      query: z.string().min(2).describe("Texte à rechercher"),
      max_results: z.number().int().min(1).max(200).default(50).describe("Nombre maximum de résultats"),
    },
  },
  async ({ query, max_results }) => {
    const needle = normalize(query);
    const results: string[] = [];
    for (const file of await listMarkdownFiles()) {
      if (results.length >= max_results) break;
      const lines = (await readFile(file, "utf8")).split("\n");
      const relPath = path.relative(ROOT, file);
      for (const [index, line] of lines.entries()) {
        if (normalize(line).includes(needle)) {
          results.push(`${relPath}:${index + 1}: ${line.trim().slice(0, 300)}`);
          if (results.length >= max_results) break;
        }
      }
    }
    const text = results.length > 0 ? results.join("\n") : `Aucun résultat pour « ${query} ».`;
    return { content: [{ type: "text", text }] };
  },
);

server.registerTool(
  "read_method",
  {
    title: "Lire une page de la méthode Bilan Carbone®",
    description:
      "Lit une page markdown de la méthode à partir de son chemin relatif au repo " +
      "(ex. « 4-comptabilisation/README.md »). Sans argument, retourne la liste des pages disponibles.",
    inputSchema: {
      path: z.string().optional().describe("Chemin relatif du fichier markdown à lire"),
    },
  },
  async ({ path: relPath }) => {
    if (!relPath) {
      const files = (await listMarkdownFiles()).map((file) => path.relative(ROOT, file));
      return { content: [{ type: "text", text: files.join("\n") }] };
    }
    const fullPath = path.resolve(ROOT, relPath);
    if (!fullPath.startsWith(ROOT + path.sep) || !fullPath.endsWith(".md")) {
      return {
        isError: true,
        content: [{ type: "text", text: `Chemin invalide : « ${relPath} ». Attendu : un chemin relatif vers un fichier .md du repo.` }],
      };
    }
    try {
      const text = await readFile(fullPath, "utf8");
      return { content: [{ type: "text", text }] };
    } catch {
      return {
        isError: true,
        content: [{ type: "text", text: `Fichier introuvable : « ${relPath} ». Utiliser read_method sans argument pour lister les pages.` }],
      };
    }
  },
);

await server.connect(new StdioServerTransport());
