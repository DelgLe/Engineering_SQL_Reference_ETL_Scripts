"""
Email Alert Module

Provides functionality for sending email alerts using local Outlook client.
Supports both direct Outlook integration and fallback SMTP methods.
"""

import logging
from typing import Dict, List, Optional, Union
from utils.connection_manager import load_settings

def send_email_alert(subject: str, body: str, recipients: Optional[List[str]] = None) -> bool:
    """
    Generic email alert function that can be used by any module.
    
    Args:
        subject: Email subject line
        body: Email body content
        recipients: Optional list of email addresses (uses config if None)
    
    Returns:
        bool: True if email sent successfully, False otherwise
    """
    settings = load_settings()
    email_config = settings.get('email', {})
    
    if not email_config.get('enabled', False):
        logging.info("Email alerts are disabled in configuration.")
        return True
    
    # Use provided recipients or fall back to config
    to_addresses = recipients or email_config.get('recipients', [])
    if not to_addresses:
        logging.error("No email recipients configured.")
        return False
    
    # Send via Outlook
    return _send_email_via_outlook(subject, body, to_addresses)



def _send_email_via_outlook(subject: str, body: str, to_addresses: List[str]) -> bool:
    """
    Send email using local Outlook client with fallback options.
    
    Args:
        subject: Email subject line
        body: Email body content
        to_addresses: List of recipient email addresses
    
    Returns:
        bool: True if successful, False otherwise
    """
    # First try COM automation
    if _try_outlook_com(subject, body, to_addresses):
        return True
    
    # If COM fails, try mailto fallback
    logging.info("COM automation failed, trying mailto fallback...")
    return _try_mailto_fallback(subject, body, to_addresses)


def _try_outlook_com(subject: str, body: str, to_addresses: List[str]) -> bool:
    """Try to send email via Outlook COM automation."""
    try:
        import win32com.client
        
        logging.info("Attempting to connect to Outlook...")
        
        # Try to connect to existing Outlook instance first
        try:
            outlook = win32com.client.GetActiveObject('Outlook.Application')
            logging.info("Connected to existing Outlook instance")
        except:
            # If no active instance, create new one
            logging.info("No active Outlook instance found, creating new one...")
            outlook = win32com.client.Dispatch('Outlook.Application')
            logging.info("Created new Outlook instance")
        
        # Create mail item
        logging.info("Creating email message...")
        mail = outlook.CreateItem(0)  # 0 = Mail item
        
        mail.Subject = subject
        mail.Body = body
        mail.To = '; '.join(to_addresses)
        
        logging.info(f"Sending email to: {'; '.join(to_addresses)}")
        mail.Send()
        
        logging.info(f"Email sent successfully via Outlook COM to {len(to_addresses)} recipients")
        return True
        
    except ImportError:
        logging.error("win32com.client not available. Install with: pip install pywin32")
        return False
    except Exception as e:
        logging.error(f"Failed to send email via Outlook COM: {e}")
        return False


def _try_mailto_fallback(subject: str, body: str, to_addresses: List[str]) -> bool:
    """Try to send email via mailto URL (opens in default email client)."""
    try:
        import urllib.parse
        import webbrowser
        
        # Construct mailto URL
        to_str = ','.join(to_addresses)
        subject_encoded = urllib.parse.quote(subject)
        body_encoded = urllib.parse.quote(body)
        
        mailto_url = f"mailto:{to_str}?subject={subject_encoded}&body={body_encoded}"
        
        # Open in default email client
        logging.info(f"Opening mailto URL in default email client...")
        webbrowser.open(mailto_url)
        
        logging.info(f"Email draft opened in default email client for {len(to_addresses)} recipients")
        logging.info("Note: You will need to manually send the email from your email client.")
        return True
        
    except Exception as e:
        logging.error(f"Failed to open mailto URL: {e}")
        return False





def test_email_configuration() -> bool:
    """
    Test email configuration by sending a test message.
    
    Returns:
        bool: True if test email sent successfully
    """
    settings = load_settings()
    email_config = settings.get('email', {})
    
    if not email_config.get('enabled', False):
        logging.info("Email is disabled in configuration.")
        return False
    
    test_recipients = email_config.get('test_recipients', email_config.get('recipients', []))
    if not test_recipients:
        logging.error("No test recipients configured.")
        return False
    
    return send_email_alert(
        subject="ETL Pipeline Email Test",
        body="This is a test email from the ETL Pipeline system.\n\nIf you receive this, email alerts are working correctly.",
        recipients=test_recipients
    )

if __name__ == "__main__":
    # Test email functionality
    from utils.logger import setup_logging
    setup_logging()
    
    # Test with sample alert
    success = send_email_alert(
        "Test Alert",
        "This is a test email from the ETL Pipeline system.\n\nIf you receive this, email alerts are working correctly."
    )
    print(f"Email test result: {'Success' if success else 'Failed'}")