// What a real frontend's bundler does, in one line: the files a browser opens, in `dist`.
import { cpSync } from "node:fs";

cpSync("src", "dist", { recursive: true });
