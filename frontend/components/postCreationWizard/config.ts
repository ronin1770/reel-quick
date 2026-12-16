export const fontFamilies = ["FreeSans", "FreeSerif", "FreeMono", "DejaVuSans", "DejaVuSerif"] as const;
export const fontSizes = [24, 32, 40, 48, 64, 72] as const;
export const fontColors = [
  { name: "White", value: "#FFFFFF" },
  { name: "Black", value: "#000000" },
  { name: "Yellow", value: "#FFFF00" },
  { name: "Red", value: "#FF0000" },
  { name: "Cyan", value: "#00FFFF" },
] as const;
export const textLimits = { hookTitle: 120, hookDescription: 300, watermark: 80 } as const;
export type TextKey = keyof typeof textLimits;
export type TextStyle = { text: string; fontFamily: string; fontSize: number; fontColor: string };
export type OnScreenTextConfig = Record<TextKey, TextStyle>;
export type ValidationErrors = Partial<Record<TextKey | `${TextKey}.${"fontFamily" | "fontSize" | "fontColor"}`, string>>;

const defaultStyle = (fontSize: number): TextStyle => ({ text: "", fontFamily: "FreeSans", fontSize, fontColor: "#FFFFFF" });
export const createDefaultConfig = (): OnScreenTextConfig => ({
  hookTitle: defaultStyle(64),
  hookDescription: defaultStyle(32),
  watermark: defaultStyle(24),
});

export function validateConfig(config: OnScreenTextConfig): ValidationErrors {
  const errors: ValidationErrors = {};
  for (const key of Object.keys(textLimits) as TextKey[]) {
    const field = config[key];
    const trimmed = field.text.trim();
    if (key === "hookTitle" && !trimmed) errors[key] = "Hook Title is required.";
    else if (trimmed.length > textLimits[key]) errors[key] = `Use ${textLimits[key]} characters or fewer.`;
    if (!fontFamilies.includes(field.fontFamily as (typeof fontFamilies)[number])) errors[`${key}.fontFamily`] = "Choose a supported font.";
    if (!fontSizes.includes(field.fontSize as (typeof fontSizes)[number])) errors[`${key}.fontSize`] = "Choose a supported font size.";
    if (!fontColors.some(({ value }) => value === field.fontColor)) errors[`${key}.fontColor`] = "Choose a supported font color.";
  }
  return errors;
}

export function trimConfig(config: OnScreenTextConfig): OnScreenTextConfig {
  return {
    hookTitle: { ...config.hookTitle, text: config.hookTitle.text.trim() },
    hookDescription: { ...config.hookDescription, text: config.hookDescription.text.trim() },
    watermark: { ...config.watermark, text: config.watermark.text.trim() },
  };
}
