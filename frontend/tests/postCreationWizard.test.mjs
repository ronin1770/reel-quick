import test from 'node:test';
import assert from 'node:assert/strict';
import { createDefaultConfig, trimConfig, validateConfig, fontFamilies, fontSizes, fontColors, textLimits } from '../components/postCreationWizard/config.ts';

test('required title and optional text', () => {
  const config = createDefaultConfig();
  assert.equal(validateConfig(config).hookTitle, 'Hook Title is required.');
  config.hookTitle.text = '  A title  ';
  assert.deepEqual(validateConfig(config), {});
  assert.equal(trimConfig(config).hookTitle.text, 'A title');
  assert.equal(config.hookTitle.text, '  A title  ');
});

test('independent styles and allowed values', () => {
  const config = createDefaultConfig();
  config.hookTitle.text = 'Title';
  config.hookTitle.fontFamily = fontFamilies[1];
  config.hookTitle.fontSize = fontSizes[3];
  config.hookTitle.fontColor = fontColors[2].value;
  assert.equal(config.hookDescription.fontFamily, fontFamilies[0]);
  assert.equal(config.hookDescription.fontSize, 32);
  assert.equal(config.watermark.fontColor, '#FFFFFF');
  assert.deepEqual(validateConfig(config), {});
  config.watermark.fontFamily = 'Not installed';
  config.watermark.fontSize = -1;
  config.watermark.fontColor = '#123456';
  const errors = validateConfig(config);
  assert.ok(errors['watermark.fontFamily']);
  assert.ok(errors['watermark.fontSize']);
  assert.ok(errors['watermark.fontColor']);
});

test('length boundaries', () => {
  for (const key of Object.keys(textLimits)) {
    const config = createDefaultConfig();
    config.hookTitle.text = 'Title';
    config[key].text = 'x'.repeat(textLimits[key]);
    assert.deepEqual(validateConfig(config), {});
    config[key].text += 'x';
    assert.ok(validateConfig(config)[key]);
  }
});
