package com.example.tests;

import org.openqa.selenium.By;
import org.openqa.selenium.WebDriver;
import org.openqa.selenium.WebElement;
import org.openqa.selenium.chrome.ChromeDriver;
import org.openqa.selenium.support.ui.ExpectedConditions;
import org.openqa.selenium.support.ui.WebDriverWait;
import org.testng.Assert;
import org.testng.annotations.AfterMethod;
import org.testng.annotations.BeforeMethod;
import org.testng.annotations.Test;

import java.time.Duration;

public class LoginTest {

    private WebDriver driver;
    private WebDriverWait wait;
    private static final String BASE_URL = "https://the-internet.herokuapp.com/login";

    @BeforeMethod
    public void setUp() {
        driver = new ChromeDriver();
        driver.manage().window().maximize();
        driver.manage().timeouts().implicitlyWait(Duration.ofSeconds(10));
        wait = new WebDriverWait(driver, Duration.ofSeconds(10));
    }

    @Test(description = "Verify successful user login with valid credentials")
    public void testSuccessfulLogin() {
        driver.get(BASE_URL);

        WebElement usernameInput = wait.until(
            ExpectedConditions.visibilityOfElementLocated(By.id("username"))
        );
        usernameInput.clear();
        usernameInput.sendKeys("tomsmith");

        WebElement passwordInput = driver.findElement(By.id("password"));
        passwordInput.clear();
        passwordInput.sendKeys("SuperSecretPassword!");

        WebElement loginButton = driver.findElement(By.cssSelector("button[type='submit']"));
        loginButton.click();

        WebElement flashMessage = wait.until(
            ExpectedConditions.visibilityOfElementLocated(By.id("flash"))
        );

        Assert.assertTrue(flashMessage.isDisplayed(), "Flash message should be visible");
        Assert.assertTrue(flashMessage.getText().contains("You logged into a secure area!"),
                "Success message text mismatch");

        WebElement logoutButton = driver.findElement(By.xpath("//a[@href='/logout']"));
        Assert.assertTrue(logoutButton.isDisplayed(), "Logout button should be displayed");
    }

    @Test(description = "Verify login failure with invalid credentials")
    public void testInvalidLogin() {
        driver.get(BASE_URL);

        WebElement usernameInput = wait.until(
            ExpectedConditions.visibilityOfElementLocated(By.id("username"))
        );
        usernameInput.sendKeys("invalid_user");

        WebElement passwordInput = driver.findElement(By.id("password"));
        passwordInput.sendKeys("invalid_password");

        WebElement loginButton = driver.findElement(By.xpath("//button[@class='radius']"));
        loginButton.click();

        WebElement flashMessage = wait.until(
            ExpectedConditions.visibilityOfElementLocated(By.id("flash"))
        );

        Assert.assertTrue(flashMessage.getText().contains("Your username is invalid!"),
                "Error message text mismatch");
    }

    @AfterMethod
    public void tearDown() {
        if (driver != null) {
            driver.quit();
        }
    }
}