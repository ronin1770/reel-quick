"use client";

import { fontColors, fontFamilies, fontSizes, textLimits, type TextKey, type TextStyle, type ValidationErrors } from "@/components/postCreationWizard/config";

type Props = {
  fieldKey: TextKey;
  label: string;
  value: TextStyle;
  errors: ValidationErrors;
  onChange: (value: TextStyle) => void;
  inputRef?: React.Ref<HTMLInputElement>;
};

export default function TextStyleSection({ fieldKey, label, value, errors, onChange, inputRef }: Props) {
  const id = `post-wizard-${fieldKey}`;
  const update = (patch: Partial<TextStyle>) => onChange({ ...value, ...patch });
  const textError = errors[fieldKey];
  return (
    <section className="neon-card rounded-3xl p-5 sm:p-7" aria-labelledby={`${id}-heading`}>
      <h2 id={`${id}-heading`} className="font-display text-xl font-semibold">{label}</h2>
      <div className="mt-5 grid min-w-0 gap-4 lg:grid-cols-[minmax(0,2fr)_repeat(3,minmax(0,1fr))]">
        <div className="min-w-0">
          <label htmlFor={`${id}-text`} className="mb-2 block text-sm font-semibold text-soft">{label}{fieldKey === "hookTitle" ? " *" : ""}</label>
          <input id={`${id}-text`} ref={inputRef} className="neon-input" value={value.text} onChange={(event) => update({ text: event.target.value })} aria-invalid={Boolean(textError)} aria-describedby={textError ? `${id}-text-error` : undefined} maxLength={textLimits[fieldKey] + 1} required={fieldKey === "hookTitle"} />
          {textError && <p id={`${id}-text-error`} role="alert" className="mt-2 text-sm" style={{ color: "var(--error-text)" }}>{textError}</p>}
        </div>
        <div className="min-w-0">
          <label htmlFor={`${id}-font`} className="mb-2 block text-sm font-semibold text-soft">Font</label>
          <select id={`${id}-font`} className="neon-input" value={value.fontFamily} onChange={(event) => update({ fontFamily: event.target.value })} aria-invalid={Boolean(errors[`${fieldKey}.fontFamily`])} aria-describedby={errors[`${fieldKey}.fontFamily`] ? `${id}-font-error` : undefined}>
            {fontFamilies.map((font) => <option key={font} value={font}>{font}</option>)}
          </select>
          {errors[`${fieldKey}.fontFamily`] && <p id={`${id}-font-error`} role="alert">{errors[`${fieldKey}.fontFamily`]}</p>}
        </div>
        <div className="min-w-0">
          <label htmlFor={`${id}-size`} className="mb-2 block text-sm font-semibold text-soft">Font Size</label>
          <select id={`${id}-size`} className="neon-input" value={value.fontSize} onChange={(event) => update({ fontSize: Number(event.target.value) })} aria-invalid={Boolean(errors[`${fieldKey}.fontSize`])} aria-describedby={errors[`${fieldKey}.fontSize`] ? `${id}-size-error` : undefined}>
            {fontSizes.map((size) => <option key={size} value={size}>{size} px</option>)}
          </select>
          {errors[`${fieldKey}.fontSize`] && <p id={`${id}-size-error`} role="alert">{errors[`${fieldKey}.fontSize`]}</p>}
        </div>
        <div className="min-w-0">
          <label htmlFor={`${id}-color`} className="mb-2 block text-sm font-semibold text-soft">Font Color</label>
          <select id={`${id}-color`} className="neon-input" value={value.fontColor} onChange={(event) => update({ fontColor: event.target.value })} aria-invalid={Boolean(errors[`${fieldKey}.fontColor`])} aria-describedby={errors[`${fieldKey}.fontColor`] ? `${id}-color-error` : undefined}>
            {fontColors.map(({ name, value: color }) => <option key={color} value={color}>{name}</option>)}
          </select>
          {errors[`${fieldKey}.fontColor`] && <p id={`${id}-color-error`} role="alert">{errors[`${fieldKey}.fontColor`]}</p>}
        </div>
      </div>
    </section>
  );
}
