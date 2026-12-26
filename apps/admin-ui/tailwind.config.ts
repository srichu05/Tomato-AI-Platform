import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    "./lib/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      fontFamily: {
        display: ["var(--font-space-grotesk)", "system-ui", "sans-serif"],
        sans: ["var(--font-inter)", "system-ui", "-apple-system", "sans-serif"],
        mono: ["var(--font-plus-jakarta)", "system-ui", "sans-serif"],
      },
      colors: {
        paper: "#F6F5F1",
        rule: "#E2DFD7",
        ink: {
          DEFAULT: "#111111",
          secondary: "#52524E",
          muted: "#8A8880",
        },
        vermilion: {
          DEFAULT: "#D9381E",
          hover: "#BF3019",
        },
      },
    },
  },
  plugins: [],
};

export default config;
