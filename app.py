from flask import Flask, render_template, request, redirect, flash, url_for
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timedelta
from apscheduler.schedulers.background import BackgroundScheduler
import pywhatkit
import time
import atexit
import logging

app = Flask(__name__)
app.secret_key = 'your_secret_key_change_this'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///messages.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)

# Set up logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Define model
class ScheduledMessage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    phone = db.Column(db.String(20), nullable=False)
    message = db.Column(db.Text, nullable=False)
    time_str = db.Column(db.String(5), nullable=False)  # "HH:MM"
    date_str = db.Column(db.String(10), nullable=False)  # "YYYY-MM-DD"
    scheduled_at = db.Column(db.DateTime, default=datetime.utcnow)
    sent = db.Column(db.Boolean, default=False)
    error_message = db.Column(db.Text, nullable=True)

    def __repr__(self):
        return f"<Message {self.phone} at {self.date_str} {self.time_str}>"

with app.app_context():
    db.create_all()

def validate_phone_number(phone):
    """Validate phone number format"""
    if not phone.startswith('+'):
        return False, "Phone number must start with country code (e.g., +1234567890)"
    if not phone[1:].isdigit():
        return False, "Phone number must contain only digits after the +"
    if len(phone) < 10:
        return False, "Phone number seems too short"
    return True, ""

def validate_datetime(date_str, time_str):
    """Validate that the scheduled time is in the future"""
    try:
        scheduled_datetime = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M")
        if scheduled_datetime <= datetime.now():
            return False, "Scheduled time must be in the future"
        return True, ""
    except ValueError:
        return False, "Invalid date or time format"

@app.route('/', methods=['GET', 'POST'])
def index():
    if request.method == 'POST':
        phone = request.form['phone'].strip()
        message = request.form['message'].strip()
        time_str = request.form['time']
        date_str = request.form['date']

        # Validate inputs
        if not phone or not message or not time_str or not date_str:
            flash("❌ All fields are required.", "error")
            return redirect(url_for('index'))

        # Validate phone number
        phone_valid, phone_error = validate_phone_number(phone)
        if not phone_valid:
            flash(f"❌ {phone_error}", "error")
            return redirect(url_for('index'))

        # Validate datetime
        datetime_valid, datetime_error = validate_datetime(date_str, time_str)
        if not datetime_valid:
            flash(f"❌ {datetime_error}", "error")
            return redirect(url_for('index'))

        try:
            new_msg = ScheduledMessage(
                phone=phone, 
                message=message, 
                time_str=time_str,
                date_str=date_str
            )
            db.session.add(new_msg)
            db.session.commit()

            flash("✅ Message scheduled successfully!", "success")
            logger.info(f"Message scheduled: {phone} at {date_str} {time_str}")

        except Exception as e:
            flash(f"❌ Database error: {str(e)}", "error")
            logger.error(f"Database error: {e}")

        return redirect(url_for('index'))

    # Get all messages for display
    messages = ScheduledMessage.query.order_by(ScheduledMessage.scheduled_at.desc()).all()
    return render_template('index.html', messages=messages)

@app.route('/delete/<int:message_id>')
def delete_message(message_id):
    try:
        message = ScheduledMessage.query.get_or_404(message_id)
        if not message.sent:
            db.session.delete(message)
            db.session.commit()
            flash("✅ Message deleted successfully!", "success")
        else:
            flash("❌ Cannot delete already sent message.", "error")
    except Exception as e:
        flash(f"❌ Error deleting message: {str(e)}", "error")
    
    return redirect(url_for('index'))

def send_due_messages():
    """Background job to check and send messages"""
    with app.app_context():
        try:
            now = datetime.now()
            current_date = now.strftime("%Y-%m-%d")
            current_time = now.strftime("%H:%M")

            # Find messages due now
            due_messages = ScheduledMessage.query.filter_by(
                sent=False,
                date_str=current_date,
                time_str=current_time
            ).all()

            for msg in due_messages:
                try:
                    logger.info(f"Attempting to send message to {msg.phone}")
                    
                    # Send WhatsApp message
                    pywhatkit.sendwhatmsg_instantly(
                        msg.phone, 
                        msg.message, 
                        wait_time=15,  # Wait 15 seconds for WhatsApp to load
                        tab_close=True,
                        close_time=3
                    )
                    
                    # Mark as sent
                    msg.sent = True
                    db.session.commit()
                    
                    logger.info(f"✅ Successfully sent message to {msg.phone}")
                    
                    # Wait between messages to avoid being flagged
                    time.sleep(10)
                    
                except Exception as e:
                    error_msg = f"Failed to send: {str(e)}"
                    msg.error_message = error_msg
                    db.session.commit()
                    logger.error(f"❌ {error_msg} for message {msg.id}")
                    
        except Exception as e:
            logger.error(f"Error in send_due_messages: {e}")

# Initialize scheduler
scheduler = BackgroundScheduler()
scheduler.add_job(
    func=send_due_messages,
    trigger="interval",
    minutes=1,  # Check every minute for better accuracy
    id='message_sender'
)

def start_scheduler():
    """Start the scheduler if not already running"""
    try:
        scheduler.start()
        logger.info("Scheduler started successfully")
    except Exception as e:
        logger.error(f"Failed to start scheduler: {e}")

# Shut down scheduler when exiting
atexit.register(lambda: scheduler.shutdown())

if __name__ == '__main__':
    start_scheduler()
    
    # Run Flask app
    try:
        app.run(debug=True, use_reloader=False)  # use_reloader=False prevents scheduler duplication
    except KeyboardInterrupt:
        logger.info("Application stopped by user")
        scheduler.shutdown()