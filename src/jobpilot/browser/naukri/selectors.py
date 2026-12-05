"""EVERY Naukri selector lives here.

WHY: Naukri changes its markup just like LinkedIn. With all selectors in one
file (each as an ordered list of fallbacks) a UI change is a one-file fix
instead of a hunt through the module.

HOW TO FIX A BROKEN SELECTOR: open the page, right-click the element ->
Inspect, then add the new XPath/CSS at the FRONT of the relevant list. Old
entries can stay as fallbacks.

NOTE: These are best-effort starting points. Naukri's live DOM must be
inspected (Chrome DevTools) and these entries adjusted at the front of the
lists before the first real run.
"""
from ..helpers import CSS
from ..helpers import XP

# ------------------------------------------------------------------ login
LOGIN_URL = "https://www.naukri.com/mnjuser/homepage"
LOGIN_EMAIL = [XP("//input[@type='email' or contains(@placeholder,'Email')]"),
               XP("//input[contains(@id,'email') or contains(@name,'email')]"),
               CSS("input[type='email']")]
LOGIN_PASSWORD = [XP("//input[@type='password' or contains(@placeholder,'Password')]"),
                  XP("//input[contains(@id,'pass') or contains(@name,'pass')]"),
                  CSS("input[type='password']")]
LOGIN_SUBMIT = [XP("//button[contains(.,'Login') or contains(.,'Sign in')]"),
                XP("//input[@type='submit']"),
                CSS("button[type='submit']")]
LOGIN_FAILED_TEXT = ["invalid", "incorrect", "wrong email", "wrong password"]

# Blocked / verification states
CAPTCHA_MARKERS = ("captcha", "verify", "verification", "security-check", "unusual")
OTP_MARKERS = ("otp", "one-time", "verify your", "enter the code")

# ------------------------------------------------------------------ profile / dashboard
PROFILE_URL = "https://www.naukri.com/mnjuser/profile"
PROFILE_DASHBOARD_MARKERS = ("naukri.com/mnjuser", "dashboard", "my naukri")

PROFILE_EDIT_BUTTON = [XP("//a[contains(.,'Edit Profile') or contains(.,'edit profile')]"),
                       XP("//button[contains(.,'Edit') and contains(.,'Profile')]"),
                       CSS("a[href*='/profile/edit']")]
HEADLINE_FIELD = [XP("//input[contains(@placeholder,'headline') or contains(@name,'headline')]"),
                  XP("//textarea[contains(@placeholder,'headline')]"),
                  CSS("input[name*='headline']")]
RESUME_UPLOAD_INPUT = [XP("//input[@type='file' and contains(@accept,'pdf')]"),
                       XP("//input[@type='file' and contains(@name,'resume')]"),
                       CSS("input[type='file']")]
RESUME_UPLOAD_BUTTON = [XP("//button[contains(.,'Upload') or contains(.,'upload')]"),
                        XP("//a[contains(.,'Upload Resume')]"),
                        CSS("button[type='button']")]
PROFILE_SAVE_BUTTON = [XP("//button[contains(.,'Save') or contains(.,'Update')]"),
                       CSS("button[type='submit']")]
PROFILE_UPDATED_TEXT = ["updated", "saved", "success", "profile has been updated"]

# ------------------------------------------------------------------ job search
SEARCH_BASE_URL = "https://www.naukri.com/"
JOB_SEARCH_URL = "https://www.naukri.com/jobs"

JOB_CARDS = [
    # current Naukri search results (verified Dec 2026)
    CSS("div.srp-jobtuple-wrapper"),
    CSS("div.cust-job-tuple"),
    CSS("div[data-job-id]"),
    XP("//div[.//a[contains(@href,'/job-listings-')]]"),
]
JOB_CARD_LINK = [CSS("a.title"),
                 XP(".//a[contains(@href,'/job-listings-') or contains(@href,'/job-listings/')]"),
                 XP(".//a")]
JOB_CARD_TITLE = [CSS("a.title"),
                  XP(".//a[contains(@href,'/job-listings-')]")]
JOB_CARD_COMPANY = [CSS("a.comp-name"),
                    XP(".//a[contains(@href,'/jobs-careers-')]"),
                    XP(".//div[contains(@class,'company')]")]
JOB_CARD_LOCATION = [CSS("span.loc"),
                     XP(".//span[contains(@class,'loc-wrap')]"),
                     XP(".//span[contains(@class,'location')]")]
JOB_CARD_EXPERIENCE = [CSS("span.exp"),
                       XP(".//span[contains(@class,'exp-wrap')]")]
JOB_CARD_SALARY = [CSS("span.sal"),
                   XP(".//span[contains(@class,'salary')]")]
JOB_CARD_POSTED = [CSS("span.job-post-day"),
                   XP(".//span[contains(@class,'job-post-day')]")]
JOB_CARD_SKILLS = [CSS("li.tag-li"),
                   XP(".//li[contains(@class,'tag-li')]")]
JOB_CARD_APPLY_BUTTON = [XP(".//button[normalize-space(.)='Apply']"),
                         CSS("button#apply-button")]
JOB_ID_FROM_URL = [XP(".//a[contains(@href,'/job-listings-') or contains(@href,'/job-listings/')]")]

# ------------------------------------------------------------------ apply flow
# Naukri's real apply UI is a right-hand chatbot drawer, not a dialog.
APPLY_MODAL = [CSS("[id*='ChatbotContainer']"),
               CSS(".chatbot_Drawer"),
               XP("//div[@role='dialog']"),
               CSS(".apply-modal")]
CHAT_QUESTION = [CSS(".botMsg.msg"), XP("//li[contains(@class,'botItem')]//span")]
CHAT_INPUT = [CSS("[contenteditable='true'].textArea"),
              CSS("[id^='userInput__']"),
              XP("//*[@contenteditable='true']")]
CHAT_SEND = [CSS("[id^='sendMsg__'] .sendMsg"),
             CSS("div.sendMsg"),
             XP("//div[contains(@class,'sendMsg')][normalize-space(.)='Save']")]
CHAT_UPLOAD = [CSS("input.chatbot_Uploader"), CSS("input[type='file']")]
CHAT_OPTION = [CSS("[id*='ChatbotContainer'] button"),
               CSS(".chatbot_Drawer button"),
               CSS(".chipMsg"),
               CSS("label")]
APPLY_DIRECT_BUTTON = [CSS("button#apply-button"),
                       XP("//button[normalize-space(.)='Apply']"),
                       XP("//button[contains(.,'Apply') and not(contains(.,'Company'))]"),
                       XP("//a[contains(@href,'/apply') or contains(@href,'/job-apply')]")]
EXTERNAL_APPLY_LINK = [XP("//button[contains(.,'Apply on company site') or contains(.,'Company Site')]"),
                       XP("//a[contains(@href,'http') and not(contains(@href,'naukri.com'))]")]
FILE_INPUT = [CSS("input[type='file']"), XP("//input[@type='file']")]
QUESTION_FIELD = [XP(".//div[.//label and (.//input or .//select or .//textarea)]"),
                  XP(".//div[contains(@class,'question')]"),
                  CSS(".question")]
QUESTION_LABEL = [XP(".//label"), XP(".//span[contains(@class,'label')]")]
QUESTION_INPUT = [XP(".//input[not(@type) or @type='text' or @type='number' or @type='email' or @type='tel']"),
                  XP(".//textarea"), XP(".//select")]
QUESTION_RADIO = [XP(".//input[@type='radio']")]
QUESTION_CHECKBOX = [XP(".//input[@type='checkbox']")]
QUESTION_REQUIRED_MARK = [XP(".//*[contains(@class,'required')]"),
                          XP(".//span[contains(.,'*')]")]
NEXT_BUTTON = [XP("//button[contains(.,'Next') or contains(@aria-label,'Next')]"),
               XP("//input[@type='submit' and contains(@value,'Next')]")]
SUBMIT_BUTTON = [XP("//button[contains(.,'Submit') or contains(@aria-label,'Submit')]"),
                 XP("//input[@type='submit' and contains(@value,'Submit')]")]
APPLY_SUCCESS_TEXT = [
    "application submitted", "applied successfully", "successfully applied",
    "your application has been sent", "application sent successfully",
    "thank you for applying", "thank you for your responses",
    "you have applied", "successfully applied for",
]
APPLY_LIMIT_TEXT = ["daily limit", "limit exceeded", "maximum applications"]

# ------------------------------------------------------------------ helpers
def job_link(href: str) -> str:
    """Normalise a Naukri job href into an absolute URL."""
    if not href:
        return ""
    if href.startswith("http"):
        return href
    if href.startswith("/"):
        return "https://www.naukri.com" + href
    return "https://www.naukri.com/" + href
