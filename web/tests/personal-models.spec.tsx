import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { vi, test, expect } from "vitest";
import PersonalModels from "@/features/settings/sections/models/PersonalModelsSection";
const request = vi.hoisted(() => vi.fn());
test("requires a fresh key only when the saved endpoint or provider changes", async () => {
  const endpoint = "https://wenjin.invalid/v1";
  request.mockResolvedValueOnce({configured:true, provider:"openai", base_url:endpoint, model:"test"});
  render(<PersonalModels />);
  const key = screen.getByLabelText("API Key");
  const url = screen.getByLabelText(/服务地址/);
  await waitFor(() => expect(url).toHaveValue(endpoint));
  expect(key).not.toBeRequired();
  fireEvent.change(screen.getByRole("combobox"), {target:{value:"deepseek"}});
  expect(key).toBeRequired();
  expect(key).not.toHaveAttribute("placeholder", expect.stringContaining("留空"));
  fireEvent.change(screen.getByRole("combobox"), {target:{value:"openai"}});
  fireEvent.change(url, {target:{value:"https://other.invalid"}});
  expect(key).toBeRequired();
  fireEvent.change(url, {target:{value:endpoint}});
  expect(key).not.toBeRequired();
});
vi.mock("@/shared/api/client", () => ({requestJson: request}));
vi.mock("@/components/access/CapabilityAccessContext", () => ({useCapabilityAccess: () => ({refresh: vi.fn()})}));
test("student saves private model and clears secret input", async () => {
  request.mockResolvedValueOnce({configured:false}).mockResolvedValueOnce({
    configured:true, provider:"deepseek", base_url:"", model:"deepseek-chat",
  });
  render(<PersonalModels />);
  await waitFor(() => expect(screen.getByRole("button", {name:"保存配置"})).toBeEnabled());
  fireEvent.change(screen.getByLabelText("模型 ID"), {target:{value:"deepseek-chat"}});
  fireEvent.change(screen.getByLabelText("API Key"), {target:{value:"fixture-key"}});
  fireEvent.click(screen.getByRole("button", {name:"保存配置"}));
  await screen.findByRole("status");
  expect(JSON.parse(request.mock.calls[1][1].body)).toMatchObject({provider:"deepseek", model:"deepseek-chat", api_key:"fixture-key"});
  expect(screen.getByLabelText("API Key")).toHaveValue("");
});
