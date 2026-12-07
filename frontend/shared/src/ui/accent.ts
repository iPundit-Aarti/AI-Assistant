/*
 * A customer's accent colour (task 7.3, DESIGN §17.1: one accent colour, configurable for
 * the brand). Turns one "#rrggbb" colour into the --accent* tokens of tokens.css, as CSS
 * variables to set on an element: everything inside it (buttons, links, focus rings)
 * uses the new accent. The widget sets them on its root; the portal's preview on itself.
 */
import type { CSSProperties } from "react";

const HEX = /^#[0-9a-fA-F]{6}$/;

/** True for a colour `accentStyle` accepts ("#rrggbb", as the server stores it). */
export function isAccentColor(value: unknown): value is string {
  return typeof value === "string" && HEX.test(value);
}

/** WCAG relative luminance of "#rrggbb" (0 = black, 1 = white). */
export function luminance(hex: string): number {
  const channel = (start: number) => {
    const value = parseInt(hex.slice(start, start + 2), 16) / 255;
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5);
}

/** Text on the accent colour: white or black, whichever contrasts more (WCAG ratio). */
export function contrastOn(hex: string): "white" | "black" {
  const light = luminance(hex);
  const withWhite = 1.05 / (light + 0.05);
  const withBlack = (light + 0.05) / 0.05;
  return withWhite >= withBlack ? "white" : "black";
}

/**
 * The --accent* variables for `color`; an empty object (Lumen's default accent) when
 * `color` is missing or isn't "#rrggbb".
 */
export function accentStyle(color: string | null | undefined): CSSProperties {
  if (!isAccentColor(color)) return {};
  const accent = color.toLowerCase();
  return {
    "--accent": accent,
    "--accent-hover": `color-mix(in srgb, ${accent} 85%, black)`,
    "--accent-contrast": contrastOn(accent),
    "--accent-subtle": `color-mix(in srgb, ${accent} 12%, var(--surface-raised))`,
    "--accent-text": `color-mix(in srgb, ${accent} 75%, var(--text))`,
    "--ring": accent,
  } as CSSProperties;
}
