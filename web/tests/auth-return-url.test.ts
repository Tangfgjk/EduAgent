import assert from "node:assert/strict";
import test from "node:test";

import {
  browserReturnPath,
  inheritLoginHash,
  isGatewayReturnPath,
  loginHref,
  loginRegisteredHref,
  normalizeInternalReturnPath,
  registerHref,
} from "../shared/auth/return-url";

test("return URLs preserve path, query, and fragment", () => {
  const destination = browserReturnPath({
    pathname: "/notebooks/notes-1",
    search: "?record=record-2",
    hash: "#notes",
  });
  assert.equal(destination, "/notebooks/notes-1?record=record-2#notes");
  assert.equal(
    loginHref(destination),
    "/login?next=%2Fnotebooks%2Fnotes-1%3Frecord%3Drecord-2%23notes",
  );
});

test("MCP gateway consent and connections return paths round-trip through login and register", () => {
  assert.equal(isGatewayReturnPath("/consent?ticket=abc-123"), true);
  assert.equal(isGatewayReturnPath("/connections"), true);
  assert.equal(isGatewayReturnPath("/learning/projects/p1"), false);
  assert.equal(isGatewayReturnPath("https://evil.example/consent"), false);
  assert.equal(
    registerHref("/consent?ticket=abc-123"),
    "/register?next=%2Fconsent%3Fticket%3Dabc-123",
  );
  assert.equal(registerHref("/"), "/register");
  assert.equal(
    loginRegisteredHref("/consent?ticket=abc-123"),
    "/login?registered=1&next=%2Fconsent%3Fticket%3Dabc-123",
  );
  assert.equal(loginRegisteredHref("/"), "/login?registered=1");
});

test("return URLs reject external and ambiguous navigation", () => {
  for (const unsafe of [
    "https://example.com",
    "//example.com/path",
    "/\\example.com/path",
    "/%2f%2fexample.com/path",
    "/chat%0a/next",
    "javascript:alert(1)",
    "/chat\n/next",
  ]) {
    assert.equal(normalizeInternalReturnPath(unsafe), "/", unsafe);
  }
});

test("login inherits a server-invisible fragment without replacing an explicit one", () => {
  assert.equal(inheritLoginHash("/settings", "#tools"), "/settings#tools");
  assert.equal(
    inheritLoginHash("/settings#appearance", "#tools"),
    "/settings#appearance",
  );
});
