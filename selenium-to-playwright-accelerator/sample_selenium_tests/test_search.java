package com.example.selenium.tests;

import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.assertEquals;

import org.openqa.selenium.By;
import org.openqa.selenium.WebDriver;
import org.openqa.selenium.WebElement;
import org.openqa.selenium.chrome.ChromeDriver;
import org.openqa.selenium.support.ui.ExpectedConditions;
import org.openqa.selenium.support.ui.WebDriverWait;

import java.time.Duration;
import java.util.List;

public class SearchTest {

    private WebDriver driver;
    private WebDriverWait wait;

    @Before
    public void setUp() {
        driver = new ChromeDriver();
        driver.manage().window().maximize();
        wait = new WebDriverWait(driver, Duration.ofSeconds(10));
    }

    @Test
    public void testSearchFunctionality() {
        driver.get("https://example.com/search");

        WebElement searchInput = wait.until(
            ExpectedConditions.elementToBeClickable(By.id("search-input"))
        );
        searchInput.clear();
        searchInput.sendKeys("Playwright Migration");

        WebElement searchButton = driver.findElement(By.cssSelector("button[type='submit']"));
        searchButton.click();

        wait.until(
            ExpectedConditions.visibilityOfElementLocated(By.className("search-results"))
        );

        List<WebElement> results = driver.findElements(By.xpath("//div[@class='result-item']"));
        assertTrue("Expected search results to be returned", results.size() > 0);

        WebElement firstResultHeader = results.get(0).findElement(By.tagName("h3"));
        assertTrue("Result title should contain search term", 
            firstResultHeader.getText().toLowerCase().contains("playwright"));
    }

    @Test
    public void testEmptySearchShowsWarning() {
        driver.get("https://example.com/search");

        WebElement searchButton = wait.until(
            ExpectedConditions.elementToBeClickable(By.id("search-button"))
        );
        searchButton.click();

        WebElement alertMessage = wait.until(
            ExpectedConditions.visibilityOfElementLocated(By.id("alert-message"))
        );
        assertEquals("Please enter a search term", alertMessage.getText().trim());
    }

    @After
    public void tearDown() {
        if (driver != null) {
            driver.quit();
        }
    }
}