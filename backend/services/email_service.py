import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import os
import logging

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class EmailService:
    @staticmethod
    def _get_smtp_config():
        """Retrieve SMTP settings from environment variables."""
        return {
            'server': os.getenv('SMTP_SERVER', 'smtp.gmail.com'),
            'port': int(os.getenv('SMTP_PORT', '587')),
            'user': os.getenv('SMTP_EMAIL', ''),
            'password': os.getenv('SMTP_PASSWORD', ''),
            'from_email': os.getenv('SMTP_EMAIL', '')
        }

    @staticmethod
    def is_configured() -> bool:
        """Check if SMTP is usable (always True for local MailHog; credentials required otherwise)."""
        cfg = EmailService._get_smtp_config()
        if str(cfg.get('server', '')).strip().lower() in ('127.0.0.1', 'localhost'):
            return True
        user = cfg.get('user', '')
        password = cfg.get('password', '')
        if not user or not password:
            return False
        if 'your_email' in user or 'your_smtp' in password:
            return False
        return True

    @staticmethod
    def send_otp(to_email: str, otp_code: str):
        """
        Sends an OTP code to the specified email via configured SMTP server.
        Raises RuntimeError if SMTP is not configured or sending fails.
        """
        if not EmailService.is_configured():
            logger.error("SMTP credentials not configured.")
            raise RuntimeError("Email provider not configured")

        subject = "🔐 Your SDARS Login Code"
        text_body = f"Your verification code is: {otp_code}\nIt expires in 10 minutes."
        html_body = f"""
        <div style="font-family: Arial, sans-serif; padding: 20px; border: 1px solid #ddd; max-width: 400px; border-radius: 8px;">
            <h2 style="color: #6366f1;">SDARS Verification</h2>
            <p>Use the following code to log in:</p>
            <h1 style="background: #f3f4f6; padding: 10px; text-align: center; letter-spacing: 5px; color: #1f2937;">{otp_code}</h1>
            <p style="color: #6b7280; font-size: 12px;">This code expires in 10 minutes.</p>
        </div>
        """

        try:
            EmailService._send_email(to_email, subject, text_body, html_body)
        except Exception as e:
            logger.error(f"Failed to send OTP via SMTP: {e}")
            raise RuntimeError("Email provider not configured or delivery failed") from e

    @staticmethod
    def send_alert(to_email: str, zone_name: str, risk_level: str, details: str):
        """Sends a disaster alert email."""
        subject = f"⚠️ ALERT: {risk_level} Risk in {zone_name}"
        color = "#ef4444" if risk_level == "HIGH" else "#f59e0b"
        
        html_body = f"""
        <div style="font-family: Arial, sans-serif; max-width: 600px; border: 1px solid #ddd; border-top: 5px solid {color}; border-radius: 8px;">
            <div style="padding: 20px;">
                <h2 style="color: {color}; margin-top: 0;">{risk_level} Priority Alert</h2>
                <h3 style="margin: 0;">Location: {zone_name}</h3>
                <p>{details}</p>
                <a href="#" style="background: {color}; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px; display: inline-block; margin-top: 10px;">View Full Report</a>
            </div>
            <div style="background: #f9fafb; padding: 10px 20px; font-size: 12px; color: #6b7280;">
                Specific Disaster Alert & Response System (SDARS)
            </div>
        </div>
        """
        EmailService._send_email(to_email, subject, details, html_body)

    @staticmethod
    def _send_email(to_email, subject, text_body, html_body):
        config = EmailService._get_smtp_config()
        if not EmailService.is_configured():
            raise RuntimeError("Email provider not configured")
        
        needs_tls = str(config['server']).strip().lower() not in ('127.0.0.1', 'localhost')
        msg = MIMEMultipart('alternative')
        msg['Subject'] = subject
        msg['From'] = config['from_email'] or 'alerts@orion.local'
        msg['To'] = to_email

        msg.attach(MIMEText(text_body, 'plain'))
        msg.attach(MIMEText(html_body, 'html'))

        with smtplib.SMTP(config['server'], config['port'], timeout=5) as server:
            if needs_tls:
                server.starttls()
                server.login(config['user'], config['password'])
            server.send_message(msg)
            logger.info(f"Email sent to {to_email}")
