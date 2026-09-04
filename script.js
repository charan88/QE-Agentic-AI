"use strict";

(() => {
  const display = document.querySelector("#display");
  const status = document.querySelector("#status");
  const keypad = document.querySelector(".keypad");

  let currentInput = "0";
  let previousValue = null;
  let operator = null;
  let justEvaluated = false;
  let hasError = false;

  function render() {
    display.textContent = hasError ? "Error" : currentInput || "0";
    display.scrollLeft = display.scrollWidth;
  }

  function setStatus(message = "", isError = false) {
    status.textContent = message;
    status.classList.toggle("status--error", isError);
  }

  function resetState() {
    currentInput = "0";
    previousValue = null;
    operator = null;
    justEvaluated = false;
    hasError = false;
    setStatus();
    render();
  }

  function recoverFromError() {
    if (hasError) {
      currentInput = "0";
      previousValue = null;
      operator = null;
      justEvaluated = false;
      hasError = false;
      setStatus();
    }
  }

  function enterDigit(digit) {
    recoverFromError();

    if (justEvaluated) {
      currentInput = "0";
      justEvaluated = false;
    }

    if (currentInput === "0") {
      currentInput = digit;
    } else {
      currentInput += digit;
    }

    setStatus();
    render();
  }

  function enterDecimal() {
    recoverFromError();

    if (justEvaluated) {
      currentInput = "0";
      justEvaluated = false;
    }

    if (!currentInput.includes(".")) {
      currentInput += ".";
    }

    render();
  }

  function calculate(left, right, selectedOperator) {
    switch (selectedOperator) {
      case "+":
        return left + right;
      case "−":
        return left - right;
      case "×":
        return left * right;
      case "÷":
        if (right === 0) {
          return null;
        }
        return left / right;
      default:
        return right;
    }
  }

  function formatResult(value) {
    if (!Number.isFinite(value)) {
      return null;
    }

    const rounded = Number.parseFloat(value.toPrecision(12));
    return String(rounded);
  }

  function showDivisionError() {
    hasError = true;
    currentInput = "";
    previousValue = null;
    operator = null;
    justEvaluated = false;
    setStatus("Cannot divide by zero.", true);
    render();
  }

  function chooseOperator(nextOperator) {
    recoverFromError();

    const value = Number.parseFloat(currentInput);
    if (!Number.isFinite(value)) {
      return;
    }

    if (previousValue !== null && operator !== null && currentInput !== "") {
      const result = calculate(previousValue, value, operator);
      const formatted = result === null ? null : formatResult(result);

      if (formatted === null) {
        showDivisionError();
        return;
      }

      currentInput = formatted;
      previousValue = result;
    } else if (previousValue === null) {
      previousValue = value;
    }

    operator = nextOperator;
    currentInput = "";
    justEvaluated = false;
    setStatus(`${formatResult(previousValue)} ${operator}`);
    render();
  }

  function evaluate() {
    if (hasError || previousValue === null || operator === null || currentInput === "") {
      return;
    }

    const rightValue = Number.parseFloat(currentInput);
    const result = calculate(previousValue, rightValue, operator);
    const formatted = result === null ? null : formatResult(result);

    if (formatted === null) {
      showDivisionError();
      return;
    }

    currentInput = formatted;
    previousValue = null;
    operator = null;
    justEvaluated = true;
    setStatus();
    render();
  }

  function backspace() {
    if (hasError) {
      resetState();
      return;
    }

    if (justEvaluated) {
      justEvaluated = false;
    }

    if (currentInput.length <= 1 || (currentInput.length === 2 && currentInput.startsWith("-"))) {
      currentInput = "0";
    } else {
      currentInput = currentInput.slice(0, -1);
    }

    render();
  }

  function handleAction(action) {
    switch (action) {
      case "clear":
        resetState();
        break;
      case "backspace":
        backspace();
        break;
      case "decimal":
        enterDecimal();
        break;
      case "equals":
        evaluate();
        break;
      default:
        break;
    }
  }

  keypad.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) {
      return;
    }

    if (button.dataset.digit !== undefined) {
      enterDigit(button.dataset.digit);
      return;
    }

    if (button.dataset.operator) {
      chooseOperator(button.dataset.operator);
      return;
    }

    handleAction(button.dataset.action);
  });

  document.addEventListener("keydown", (event) => {
    const { key } = event;

    if (/^\d$/.test(key)) {
      event.preventDefault();
      enterDigit(key);
    } else if (key === "." || key === ",") {
      event.preventDefault();
      enterDecimal();
    } else if (key === "+" || key === "-") {
      event.preventDefault();
      chooseOperator(key === "-" ? "−" : key);
    } else if (key === "*" || key.toLowerCase() === "x") {
      event.preventDefault();
      chooseOperator("×");
    } else if (key === "/") {
      event.preventDefault();
      chooseOperator("÷");
    } else if (key === "Enter" || key === "=") {
      event.preventDefault();
      evaluate();
    } else if (key === "Backspace") {
      event.preventDefault();
      backspace();
    } else if (key === "Escape" || key.toLowerCase() === "c") {
      event.preventDefault();
      resetState();
    }
  });

  render();
})();