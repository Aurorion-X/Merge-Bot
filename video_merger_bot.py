import os
import asyncio
import subprocess
import time
import psutil
from datetime import datetime
from typing import List
from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from pyrogram.errors import FloodWait
from dotenv import load_dotenv
from pymongo import MongoClient
from gridfs import GridFS
from io import BytesIO
from PIL import Image

# Load environment variables from .env file
load_dotenv()

# Bot configuration - replace with your actual values
API_ID = int(os.environ.get("API_ID", 0))
API_HASH = os.environ.get("API_HASH", "")
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
MONGODB_URL = os.environ.get("MONGODB_URL", "mongodb://localhost:27017/")

# Initialize bot with custom session file path to avoid conflicts
app = Client(
    name=f"video_merger_bot_{int(time.time())}",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN,
    workdir="/usr/sessions/"  # Use /usr partition for sessions
)

# Initialize MongoDB connection
try:
    mongo_client = MongoClient(MONGODB_URL)
    # Test the connection
    mongo_client.admin.command('ping')
    print("MongoDB connection successful")
    db = mongo_client['video_merger_bot']
    fs = GridFS(db)  # For storing files
    thumbnails_collection = db['thumbnails']
except Exception as e:
    print(f"Error connecting to MongoDB: {e}")
    raise

# Global variables to store user data
user_videos = {}
user_states = {}
done_sending_messages = {}  # Store message IDs for "Done Sending" buttons

class ProgressCallback:
    def __init__(self, message: Message, operation: str):
        self.message = message
        self.operation = operation
        self.last_edit_time = time.time()
        self.edit_interval = 2  # Updated to 2 seconds as requested

    async def update(self, progress_data):
        current_time = time.time()
        if current_time - self.last_edit_time >= self.edit_interval:
            try:
                await self.message.edit_text(progress_data)
                self.last_edit_time = current_time
            except FloodWait as e:
                await asyncio.sleep(e.x)
                await self.message.edit_text(progress_data)
                self.last_edit_time = current_time

async def get_video_info(video_path):
    """Get video duration and info using ffprobe"""
    cmd = [
        "ffprobe",
        "-v", "quiet",
        "-show_entries", "format=duration",
        "-of", "csv=p=0",
        video_path
    ]
    try:
        result = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await result.communicate()
        if result.returncode == 0:
            duration_str = stdout.decode().strip()
            if duration_str and duration_str != "N/A":
                return float(duration_str)
        return 0
    except Exception:
        return 0

def format_bytes(bytes_value):
    """Format bytes to human readable format"""
    for unit in ['B', 'KB', 'MB', 'GB']:
        if bytes_value < 1024.0:
            return f"{bytes_value:.2f} {unit}"
        bytes_value /= 1024.0
    return f"{bytes_value:.2f} TB"

def format_time(seconds):
    """Format seconds to HH:MM:SS"""
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"

async def download_video(client, message: Message, video_path: str, progress_callback: ProgressCallback, video_index: int = 1):
    """Download video file with progress callback"""
    start_time = time.time()
    downloaded_size = 0
    total_size = message.document.file_size if message.document else message.video.file_size

    last_update_time = time.time()
    async def progress(current, total):
        nonlocal downloaded_size, last_update_time
        downloaded_size = current
        elapsed_time = time.time() - start_time
        if elapsed_time > 0:
            speed = downloaded_size / elapsed_time
            remaining_size = total_size - downloaded_size
            eta = remaining_size / speed if speed > 0 else 0

            percentage = (downloaded_size / total_size) * 100
            downloaded_str = format_bytes(downloaded_size)
            total_str = format_bytes(total_size)
            speed_str = format_bytes(speed) + "/s"
            eta_str = format_time(eta)

            progress_data = (
                f"📥 Downloading Video {video_index}...\n\n"
                f"Progress: {percentage:.1f}%\n"
                f"Downloaded: {downloaded_str}/{total_str}\n"
                f"Speed: {speed_str}\n"
                f"ETA: {eta_str}"
            )

            # Only update every 2 seconds as requested
            current_time = time.time()
            if current_time - last_update_time >= 2:
                await progress_callback.update(progress_data)
                last_update_time = current_time

    if message.document:
        await client.download_media(message.document, file_name=video_path, progress=progress)
    elif message.video:
        await client.download_media(message.video, file_name=video_path, progress=progress)

async def merge_videos(video_paths: List[str], output_path: str, progress_callback: ProgressCallback):
    """Merge videos using ffmpeg concat demuxer which handles different formats without re-encoding"""
    print(f"Starting merge of {len(video_paths)} videos to {output_path}")

    # Create input file list for ffmpeg concat demuxer
    input_list_path = output_path + ".txt"
    try:
        with open(input_list_path, 'w', encoding='utf-8') as f:
            for path in video_paths:
                # Use relative paths from the temp directory to avoid path issues
                # FFmpeg needs the paths relative to where the txt file is located
                rel_path = os.path.relpath(path, os.path.dirname(input_list_path))
                escaped_path = rel_path.replace("'", r"'\''")  # Properly escape single quotes for ffmpeg
                f.write(f"file '{escaped_path}'\n")
        print(f"Created input list file: {input_list_path}")
    except Exception as e:
        print(f"Error creating input list file: {e}")
        return False

    # FFmpeg command using concat demuxer (handles different formats without re-encoding)
    cmd = [
        "ffmpeg",
        "-f", "concat",
        "-safe", "0",
        "-i", input_list_path,
        "-c", "copy",  # Copy streams without re-encoding
        "-map", "0",   # Map all streams from input
        "-avoid_negative_ts", "make_zero",
        "-y",  # Overwrite output file
        output_path
    ]

    print(f"Running FFmpeg command: {' '.join(cmd)}")

    try:
        # Calculate estimated duration for progress
        total_duration = sum([await get_video_info(path) for path in video_paths])
        print(f"Total duration of videos: {total_duration}s")

        # Run ffmpeg process
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )

        print(f"FFmpeg process started with PID: {process.pid}")

        # Wait for the process to complete and monitor progress
        start_time = time.time()
        last_update_time = start_time

        while process.returncode is None:
            try:
                # Check if process is still running
                # Note: asyncio.subprocess.Process doesn't have poll() method
                # We'll just check if returncode is still None
                if process.returncode is not None:
                    print(f"FFmpeg process returned code: {process.returncode}")
                    break

                # Update progress periodically (every 2 seconds as requested) to avoid spamming
                current_time = time.time()
                if current_time - last_update_time >= 2:
                    # Estimate progress based on elapsed time
                    elapsed_time = current_time - start_time
                    # For concat operations, we can't accurately estimate progress,
                    # so we'll just show elapsed time
                    progress_data = (
                        f"🎬 Merging Videos...\n\n"
                        f"Time Elapsed: {format_time(elapsed_time)}\n"
                        f"Processing {len(video_paths)} videos..."
                    )
                    await progress_callback.update(progress_data)
                    last_update_time = current_time

                # Sleep briefly before checking again
                await asyncio.sleep(1)
            except Exception as e:
                # If there's an issue with progress tracking, continue merging
                print(f"Progress tracking error: {e}")
                await asyncio.sleep(1)

        # Wait for process to finish and get output
        stdout, stderr = await process.communicate()

        print(f"FFmpeg process completed. Return code: {process.returncode}")
        if stdout:
            print(f"FFmpeg stdout: {stdout.decode()}")
        if stderr:
            print(f"FFmpeg stderr: {stderr.decode()}")

        # Clean up input list file
        if os.path.exists(input_list_path):
            os.remove(input_list_path)
            print(f"Cleaned up input list file: {input_list_path}")

        # Check if merge was successful
        success = process.returncode == 0
        if not success:
            print(f"FFmpeg failed with return code {process.returncode}")
            if stderr:
                print(f"Detailed FFmpeg stderr: {stderr.decode()}")

        return success
    except Exception as e:
        print(f"Error during merging: {e}")
        import traceback
        traceback.print_exc()
        # Clean up input list file even if there's an exception
        if os.path.exists(input_list_path):
            try:
                os.remove(input_list_path)
            except:
                pass
        return False

@app.on_message(filters.command("start"))
async def start_command(client, message: Message):
    welcome_text = (
        " Helo 😊\n\n"
        "Send me multiple video files, I'll merge them into a single video 🫡\n\n"
        "Commands:\n"
        "/start - Show this message\n"
        "/merge - Start merging process\n"
        "/cancel - Cancel current operation\n"
        "/stats - Show system statistics\n"
        "/set_thumb - Set thumbnail for merged videos"
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("Start Merging", callback_data="start_merge")]
    ])
    await message.reply_text(welcome_text, reply_markup=keyboard)

@app.on_message(filters.command("merge"))
async def merge_command(client, message: Message):
    user_id = message.from_user.id

    # If user was already in a merge process, clean up the old "Done Sending" message
    if user_id in done_sending_messages:
        old_msg_id = done_sending_messages[user_id]
        try:
            await client.delete_messages(message.chat.id, [old_msg_id])
        except Exception:
            # If deletion fails, just continue
            pass

    # Reset user state
    user_states[user_id] = "waiting_for_videos"
    user_videos[user_id] = []

    # Delete the user's /merge command message
    try:
        await message.delete()
    except Exception:
        pass

    # Send the instruction message with cancel button initially and store its ID
    initial_msg = await client.send_message(
        chat_id=message.chat.id,
        text="📤 Send video files one by one to merge",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("❌ Cancel", callback_data="cancel_merge")]
        ])
    )
    
    # Store the initial message ID for later deletion
    if not hasattr(app, 'initial_merge_msgs'):
        app.initial_merge_msgs = {}
    app.initial_merge_msgs[user_id] = initial_msg.id

@app.on_message(filters.command("cancel"))
async def cancel_command(client, message: Message):
    user_id = message.from_user.id
    if user_id in user_states:
        del user_states[user_id]
    if user_id in user_videos:
        del user_videos[user_id]
    if user_id in done_sending_messages:
        old_msg_id = done_sending_messages[user_id]
        try:
            await client.delete_messages(message.chat.id, [old_msg_id])
        except Exception:
            # If deletion fails, just continue
            pass
        del done_sending_messages[user_id]

    # Clean up the "Total videos added" message
    if hasattr(app, 'total_videos_msgs') and user_id in app.total_videos_msgs:
        try:
            await app.total_videos_msgs[user_id].delete()
            del app.total_videos_msgs[user_id]
        except:
            pass

    # Clean up the initial "Send video files one by one to merge" message
    if hasattr(app, 'initial_merge_msgs') and user_id in app.initial_merge_msgs:
        try:
            await client.delete_messages(message.chat.id, [app.initial_merge_msgs[user_id]])
            del app.initial_merge_msgs[user_id]
        except:
            pass

    # Clean up any temporary files
    temp_dir = f"/usr/temp/{user_id}/"  # Use /usr partition for temp files
    if os.path.exists(temp_dir):
        import shutil
        try:
            shutil.rmtree(temp_dir)
            print(f"Cleaned up temp directory for user {user_id} during cancellation: {temp_dir}")
        except Exception as e:
            print(f"Error cleaning up temp directory for user {user_id}: {e}")

    await message.reply_text("❌ Operation cancelled.")


@app.on_message(filters.command("stats"))
async def stats_command(client, message: Message):
    # Get RAM statistics
    ram = psutil.virtual_memory()
    ram_total = format_bytes(ram.total)
    ram_used = format_bytes(ram.used)
    ram_free = format_bytes(ram.available)

    # Get disk statistics
    disk = psutil.disk_usage('/')
    disk_total = format_bytes(disk.total)
    disk_used = format_bytes(disk.used)
    disk_free = format_bytes(disk.free)

    # Format the response message
    stats_text = (
        "📊 **System Statistics**\n\n"
        "**RAM Usage:**\n"
        f"• Total: {ram_total}\n"
        f"• Used: {ram_used}\n"
        f"• Free: {ram_free}\n\n"
        "**Disk Usage:**\n"
        f"• Total: {disk_total}\n"
        f"• Used: {disk_used}\n"
        f"• Free: {disk_free}"
    )

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("❌ Close", callback_data="close_stats")]
    ])
    
    # Store the original command message ID for later deletion
    if not hasattr(app, 'stats_command_msgs'):
        app.stats_command_msgs = {}
    
    # Send the stats message
    stats_msg = await message.reply_text(stats_text, reply_markup=keyboard)
    
    # Store the original command message ID linked to the stats message
    app.stats_command_msgs[stats_msg.id] = message.id


# User thumbnails are now stored in MongoDB

@app.on_message(filters.command("set_thumb"))
async def set_thumb_command(client, message: Message):
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("🖼️ Set", callback_data="set_thumbnail")],
        [InlineKeyboardButton("🗑️ Remove", callback_data="remove_thumbnail")]
    ])

    # Store the command message ID for later deletion
    if not hasattr(app, 'set_thumb_command_msgs'):
        app.set_thumb_command_msgs = {}
    
    # Send the options message
    options_msg = await message.reply_text("🖼️ **Thumbnail Options**\n\nSelect an option:", reply_markup=keyboard)
    
    # Store the original command message ID linked to the options message
    app.set_thumb_command_msgs[options_msg.id] = message.id


@app.on_message(filters.command("skip"))
async def skip_filename_command(client, message: Message):
    user_id = message.from_user.id
    state = user_states.get(user_id)

    if state == "waiting_for_filename":
        # Get the pending output data
        if hasattr(app, 'pending_outputs') and user_id in app.pending_outputs:
            pending_data = app.pending_outputs[user_id]

            # Remove the state
            if user_id in user_states:
                del user_states[user_id]

            # Remove the pending output data
            del app.pending_outputs[user_id]

            # Delete the filename request message
            try:
                await pending_data['filename_msg'].delete()
            except:
                pass

            # Continue with the upload using default filename
            await upload_merged_video(client, message, pending_data)
        else:
            await message.reply_text("❌ No pending operation found.")
    else:
        await message.reply_text("❌ No filename request is pending.")


@app.on_message(filters.text)
async def handle_text(client, message: Message):
    user_id = message.from_user.id
    state = user_states.get(user_id)

    if state == "waiting_for_filename":
        # Get the pending output data
        if hasattr(app, 'pending_outputs') and user_id in app.pending_outputs:
            pending_data = app.pending_outputs[user_id]

            # Remove the state
            if user_id in user_states:
                del user_states[user_id]

            # Remove the pending output data
            del app.pending_outputs[user_id]

            # Delete the filename request message
            try:
                await pending_data['filename_msg'].delete()
            except:
                pass

            # Sanitize the filename
            filename = message.text.strip()
            # Remove any invalid characters for filenames
            import re
            filename = re.sub(r'[<>:"/\\|?*]', '_', filename)

            # Get the original file extension
            original_ext = pending_data['output_path'].split('.')[-1]

            # Create new output path with custom filename
            new_output_path = f"/usr/temp/{user_id}/{filename}.{original_ext}"  # Use /usr partition

            # Rename the file
            import shutil
            shutil.move(pending_data['output_path'], new_output_path)

            # Update the pending data with new path
            pending_data['output_path'] = new_output_path

            # Continue with the upload
            await upload_merged_video(client, message, pending_data)
        else:
            await message.reply_text("❌ No pending operation found.")
    else:
        await message.reply_text("❌ No filename request is pending.")


async def validate_video_file(file_path):
    """Validate that the video file is not corrupted and contains valid data"""
    try:
        # Check if file exists and has size
        if not os.path.exists(file_path):
            print(f"File does not exist: {file_path}")
            return False
        
        file_size = os.path.getsize(file_path)
        if file_size == 0:
            print(f"File is empty: {file_path}")
            return False
            
        # Use ffprobe to check if the file is a valid video
        cmd = [
            "ffprobe",
            "-v", "error",  # Only show errors
            "-select_streams", "v:0",  # Select first video stream
            "-show_entries", "stream=codec_name,width,height,duration",
            "-of", "csv=p=0",
            file_path
        ]
        
        result = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await result.communicate()
        
        if result.returncode != 0:
            print(f"ffprobe validation failed for {file_path}: {stderr.decode()}")
            return False
        
        # If ffprobe succeeded, the file is likely valid
        print(f"File validation passed for: {file_path}")
        return True
    except Exception as e:
        print(f"Error during file validation: {e}")
        return False

async def upload_merged_video(client, message_or_callback, pending_data):
    """Helper function to upload the merged video with thumbnail if available"""
    # Extract data
    output_path = pending_data['output_path']
    videos_count = pending_data['videos_count']
    chat_id = pending_data['chat_id']
    user_id = pending_data['user_id']  # Use the stored user_id

    print(f"Attempting to retrieve thumbnail for user_id: {user_id}")

    # Validate the merged video file before uploading
    print(f"Validating merged video file: {output_path}")
    is_valid = await validate_video_file(output_path)
    
    if not is_valid:
        print(f"Merged video file is invalid or corrupted: {output_path}")
        try:
            await message_or_callback.reply_text("❌ Error: The merged video file is corrupted or invalid. Please try merging again.")
        except:
            # If message_or_callback is a callback, use its message
            await message_or_callback.message.reply_text("❌ Error: The merged video file is corrupted or invalid. Please try merging again.")
        
        # Cleanup the corrupted file
        if os.path.exists(output_path):
            try:
                os.remove(output_path)
                print(f"Removed corrupted merged video file: {output_path}")
            except Exception as e:
                print(f"Error removing corrupted merged video file {output_path}: {e}")
        
        return

    # Upload merged video
    # Need to get the original message somehow to send the progress update
    # For now, we'll send to the known chat_id
    upload_progress_msg = await client.send_message(chat_id, "📤 Uploading merged video...")
    start_time = time.time()
    uploaded_size = 0
    total_size = os.path.getsize(output_path)

    last_upload_update_time = time.time()
    async def upload_progress(current, total):
        nonlocal uploaded_size, last_upload_update_time
        uploaded_size = current
        elapsed_time = time.time() - start_time
        if elapsed_time > 0:
            speed = uploaded_size / elapsed_time
            remaining_size = total_size - uploaded_size
            eta = remaining_size / speed if speed > 0 else 0

            percentage = (uploaded_size / total_size) * 100
            uploaded_str = format_bytes(uploaded_size)
            total_str = format_bytes(total_size)
            speed_str = format_bytes(speed) + "/s"
            eta_str = format_time(eta)

            filename = os.path.basename(output_path)
            progress_data = (
                f"📤 Uploading {filename}...\n\n"
                f"Progress: {percentage:.1f}%\n"
                f"Uploaded: {uploaded_str}/{total_str}\n"
                f"Speed: {speed_str}\n"
                f"ETA: {eta_str}"
            )

            # Only update every 2 seconds as requested
            current_time = time.time()
            if current_time - last_upload_update_time >= 2:
                await upload_progress_msg.edit_text(progress_data)
                last_upload_update_time = current_time

    # Check if user has a thumbnail set in MongoDB
    print(f"Querying MongoDB for user_id: {user_id}")
    thumbnail_record = thumbnails_collection.find_one({"user_id": user_id})

    # Debug: Print if thumbnail exists
    print(f"Thumbnail record for user {user_id}: {thumbnail_record is not None}")
    if thumbnail_record:
        print(f"Thumbnail record details: {thumbnail_record}")

    # Send the merged video via send_document with thumbnail if available
    if thumbnail_record:
        try:
            # Get the file from GridFS
            file_id = thumbnail_record.get("file_id")
            print(f"Retrieved file_id for user {user_id}: {file_id}")

            thumbnail_file = fs.get(file_id)

            # Save the thumbnail temporarily to send it
            temp_thumb_path = f"/usr/temp/user_{user_id}_thumb_temp.jpg"  # Use /usr partition
            os.makedirs("/usr/temp/", exist_ok=True)

            with open(temp_thumb_path, "wb") as temp_thumb:
                temp_thumb.write(thumbnail_file.read())

            # Verify the file was saved and has content
            file_size = os.path.getsize(temp_thumb_path) if os.path.exists(temp_thumb_path) else 0
            print(f"Saved thumbnail file size: {file_size} bytes")

            if os.path.exists(temp_thumb_path) and file_size > 0:
                # Additional check: ensure the thumbnail meets Telegram's requirements
                # Telegram requires thumbnails to be JPEG, less than 200KB, and max 320x320px
                try:
                    image = Image.open(temp_thumb_path)
                    width, height = image.size

                    print(f"Thumbnail dimensions: {width}x{height}")

                    # If dimensions are too large, resize again
                    if width > 320 or height > 320:
                        image.thumbnail((320, 320), Image.Resampling.LANCZOS)
                        image.save(temp_thumb_path, format='JPEG', quality=85, optimize=True)

                    # Get the filename with extension for the caption
                    filename_with_ext = os.path.basename(output_path)
                    await client.send_document(
                        chat_id=chat_id,
                        document=output_path,
                        thumb=temp_thumb_path,
                        caption=filename_with_ext,
                        progress=upload_progress
                    )
                except Exception as img_error:
                    print(f"Image processing error: {img_error}")
                    # If image processing fails, send without thumbnail
                    # Get the filename with extension for the caption
                    filename_with_ext = os.path.basename(output_path)
                    await client.send_document(
                        chat_id=chat_id,
                        document=output_path,
                        caption=filename_with_ext,
                        progress=upload_progress
                    )
            else:
                # If the thumbnail file is empty or doesn't exist, send without thumbnail
                # Get the filename with extension for the caption
                filename_with_ext = os.path.basename(output_path)
                await client.send_document(
                    chat_id=chat_id,
                    document=output_path,
                    caption=filename_with_ext,
                    progress=upload_progress
                )

            # Clean up the temporary thumbnail file
            if os.path.exists(temp_thumb_path):
                os.remove(temp_thumb_path)

        except Exception as e:
            # If sending with thumbnail fails, send without thumbnail
            print(f"Error sending document with thumbnail: {e}")
            await client.send_document(
                chat_id=chat_id,
                document=output_path,
                caption=f"🎬 Merged video ({videos_count} clips)",
                progress=upload_progress
            )
    else:
        # Get the filename with extension for the caption
        filename_with_ext = os.path.basename(output_path)
        await client.send_document(
            chat_id=chat_id,
            document=output_path,
            caption=filename_with_ext,
            progress=upload_progress
        )

    # Edit the upload progress message to show success
    try:
        await upload_progress_msg.edit_text("✅ Merged File verified and uploaded Successfully.")
    except:
        pass  # Ignore if message was already deleted

    # Cleanup temporary files after upload is complete
    print(f"Upload complete for user {user_id}. Cleaning up temporary files...")

    # Clean up user's temporary files
    temp_dir = f"/usr/temp/{user_id}/"  # Use /usr partition
    if os.path.exists(temp_dir):
        import shutil
        try:
            shutil.rmtree(temp_dir)
            print(f"Successfully removed temporary directory for user {user_id}: {temp_dir}")
        except Exception as e:
            print(f"Error removing temporary directory for user {user_id}: {e}")

    # Clean up any other temporary files associated with this operation
    if os.path.exists(output_path):
        try:
            os.remove(output_path)
            print(f"Successfully removed merged video file: {output_path}")
        except Exception as e:
            print(f"Error removing merged video file {output_path}: {e}")


@app.on_callback_query(filters.regex("set_thumbnail"))
async def set_thumbnail_callback(client, callback_query):
    user_id = callback_query.from_user.id
    # Set user state to expect a thumbnail
    user_states[user_id] = "waiting_for_thumbnail"
    # Edit the message to inform user to send a photo
    await callback_query.message.edit_text("📸 Please send an image to set as your thumbnail.")
    # Store the message ID for later deletion
    if not hasattr(app, 'thumbnail_request_msgs'):
        app.thumbnail_request_msgs = {}
    app.thumbnail_request_msgs[user_id] = callback_query.message.id
    await callback_query.answer()


@app.on_callback_query(filters.regex("remove_thumbnail"))
async def remove_thumbnail_callback(client, callback_query):
    user_id = callback_query.from_user.id

    # Find the thumbnail record for this user
    thumbnail_record = thumbnails_collection.find_one({"user_id": user_id})

    if thumbnail_record:
        # Get the file_id from the record
        file_id = thumbnail_record.get("file_id")

        # Delete the file from GridFS
        if file_id:
            try:
                fs.delete(file_id)
            except Exception as e:
                print(f"Error deleting thumbnail from GridFS: {e}")

        # Remove the record from the collection
        delete_result = thumbnails_collection.delete_one({"user_id": user_id})
        print(f"Deleted thumbnail record for user {user_id}, deleted_count: {delete_result.deleted_count}")

        await callback_query.message.reply_text("✅ Thumbnail removed successfully!")
    else:
        await callback_query.message.reply_text("❌ No thumbnail was set to remove.")
    await callback_query.answer()


@app.on_message(filters.photo)
async def handle_photo(client, message: Message):
    user_id = message.from_user.id
    state = user_states.get(user_id)

    if state == "waiting_for_thumbnail":
        try:
            print(f"Received photo from user {user_id}")

            # Download the photo data
            photo_data = await client.download_media(message.photo.file_id, in_memory=True)
            print(f"Downloaded photo data, type: {type(photo_data)}")

            # Process the image to meet Telegram's thumbnail requirements
            # Telegram requires JPEG thumbnails, max 200KB, max 320x320 pixels
            image = Image.open(photo_data)
            print(f"Opened image with mode: {image.mode}, size: {image.size}")

            # Convert to RGB if necessary (for transparency handling)
            if image.mode in ('RGBA', 'LA', 'P'):
                image = image.convert('RGB')
                print("Converted image to RGB mode")

            # Resize image to fit within 320x320 while maintaining aspect ratio
            image.thumbnail((320, 320), Image.Resampling.LANCZOS)
            print(f"Resized image to: {image.size}")

            # Save to bytes buffer
            buffer = BytesIO()
            image.save(buffer, format='JPEG', quality=85, optimize=True)
            buffer.seek(0)
            print(f"Saved image to buffer, size: {buffer.tell()} bytes")

            # Store the processed thumbnail in MongoDB GridFS
            file_id = fs.put(buffer, filename=f"user_{user_id}_thumb.jpg", user_id=user_id)
            print(f"Stored thumbnail in GridFS with file_id: {file_id}")

            # Update the thumbnail reference in the thumbnails collection
            result = thumbnails_collection.update_one(
                {"user_id": user_id},
                {"$set": {"file_id": file_id, "updated_at": datetime.now()}},
                upsert=True
            )
            print(f"Updated thumbnail record in MongoDB for user {user_id}, matched_count: {result.matched_count}, upserted_id: {result.upserted_id}")

            # Delete the thumbnail request message if stored
            if hasattr(app, 'thumbnail_request_msgs') and user_id in app.thumbnail_request_msgs:
                try:
                    msg_id = app.thumbnail_request_msgs[user_id]
                    await client.delete_messages(message.chat.id, [msg_id])
                    del app.thumbnail_request_msgs[user_id]
                except:
                    pass  # If deletion fails, continue

            # Delete the original /set_thumb command message if stored
            if hasattr(app, 'set_thumb_command_msgs'):
                # Find the command message ID associated with this user's action
                for options_msg_id, cmd_msg_id in list(app.set_thumb_command_msgs.items()):
                    try:
                        await client.delete_messages(message.chat.id, [cmd_msg_id])
                        del app.set_thumb_command_msgs[options_msg_id]
                        break  # Only delete one command message
                    except:
                        pass  # If deletion fails, continue

            # Reset user state
            if user_id in user_states:
                del user_states[user_id]
                print(f"Removed user {user_id} from user_states")

            # Reply with success message
            await message.reply_text("✅ Thumbnail set successfully! It will be applied to all your merged videos.")
        except Exception as e:
            print(f"Error saving thumbnail to MongoDB: {e}")
            import traceback
            traceback.print_exc()  # Print the full traceback for better debugging
            await message.reply_text("❌ Error saving thumbnail. Please try again.")
    else:
        await message.reply_text("❌ Please use /set_thumb command first to set a thumbnail.")

@app.on_message(filters.video | filters.document)
async def handle_video_document(client, message: Message):
    user_id = message.from_user.id
    state = user_states.get(user_id)

    # Check if it's a video file
    is_video = False
    file_size = 0

    if message.video:
        is_video = True
        file_size = message.video.file_size
    elif message.document:
        # Check if document is a video by extension
        if message.document.mime_type and message.document.mime_type.startswith("video/"):
            is_video = True
            file_size = message.document.file_size

    if not is_video:
        await message.reply_text("❌ Please send a video file.")
        return

    # Check if user is in the waiting state for videos
    if state != "waiting_for_videos":
        await message.reply_text("❌ Please use /merge command first to start the process.")
        return

    # Check total size limit (2GB)
    current_total_size = sum(
        v.video.file_size if v.video else v.document.file_size
        for v in user_videos.get(user_id, [])
    )
    if current_total_size + file_size > 2 * 1024 * 1024 * 1024:  # 2GB in bytes
        await message.reply_text("❌ Total size exceeds 2GB limit.")
        return

    # Check if user has sent too many videos
    if len(user_videos.get(user_id, [])) >= 30:
        await message.reply_text("❌ Maximum of 30 videos allowed.")
        return

    # Add video to user's list
    if user_id not in user_videos:
        user_videos[user_id] = []
    user_videos[user_id].append(message)

    # Update the original message showing total videos added with buttons
    # Store the message ID of the "Total videos added" message
    if not hasattr(app, 'total_videos_msgs'):
        app.total_videos_msgs = {}
    
    total_msg_text = f"📊 Total videos added: {len(user_videos[user_id])}"
    
    # Delete the previous "Total videos added" message if it exists
    if user_id in app.total_videos_msgs:
        try:
            await app.total_videos_msgs[user_id].delete()
        except:
            pass  # If deletion fails, just continue
    
    # Send a new message with buttons and store its reference
    try:
        new_msg = await message.reply_text(
            total_msg_text,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Done Sending", callback_data="done_sending")],
                [InlineKeyboardButton("❌ Cancel", callback_data="cancel_merge")]
            ])
        )
        app.total_videos_msgs[user_id] = new_msg
    except:
        # If reply fails, try sending to the chat directly
        try:
            new_msg = await client.send_message(
                message.chat.id,
                total_msg_text,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("✅ Done Sending", callback_data="done_sending")],
                    [InlineKeyboardButton("❌ Cancel", callback_data="cancel_merge")]
                ])
            )
            app.total_videos_msgs[user_id] = new_msg
        except:
            pass  # If all attempts fail, just continue

@app.on_callback_query(filters.regex("start_merge"))
async def start_merge_callback(client, callback_query):
    user_id = callback_query.from_user.id

    # If user was already in a merge process, clean up the old "Done Sending" message
    if user_id in done_sending_messages:
        old_msg_id = done_sending_messages[user_id]
        try:
            await client.delete_messages(callback_query.message.chat.id, [old_msg_id])
        except Exception:
            # If deletion fails, just continue
            pass

    user_states[user_id] = "waiting_for_videos"
    user_videos[user_id] = []

    try:
        # Delete the old message with the button
        await callback_query.message.delete()
    except Exception:
        pass

    # Send initial message with cancel button and store its ID
    initial_msg = await client.send_message(
        chat_id=callback_query.message.chat.id,
        text="📤 Send video files one by one to merge",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("❌ Cancel", callback_data="cancel_merge")]
        ])
    )
    
    # Store the initial message ID for later deletion
    if not hasattr(app, 'initial_merge_msgs'):
        app.initial_merge_msgs = {}
    app.initial_merge_msgs[user_id] = initial_msg.id

    await callback_query.answer()

@app.on_callback_query(filters.regex("close_stats"))
async def close_stats_callback(client, callback_query):
    try:
        # Delete the stats message
        stats_msg_id = callback_query.message.id
        await callback_query.message.delete()
        
        # Delete the original /stats command message if stored
        if hasattr(app, 'stats_command_msgs') and stats_msg_id in app.stats_command_msgs:
            original_cmd_msg_id = app.stats_command_msgs[stats_msg_id]
            try:
                await client.delete_messages(callback_query.message.chat.id, [original_cmd_msg_id])
            except:
                pass
            # Remove the mapping
            del app.stats_command_msgs[stats_msg_id]
    except:
        pass
    await callback_query.answer()

@app.on_callback_query(filters.regex("cancel_merge"))
async def cancel_merge_callback(client, callback_query):
    user_id = callback_query.from_user.id
    
    # Clean up user state
    if user_id in user_states:
        del user_states[user_id]
    if user_id in user_videos:
        del user_videos[user_id]
    if user_id in done_sending_messages:
        old_msg_id = done_sending_messages[user_id]
        try:
            await client.delete_messages(callback_query.message.chat.id, [old_msg_id])
        except Exception:
            pass
        del done_sending_messages[user_id]

    # Clean up the "Total videos added" message
    if hasattr(app, 'total_videos_msgs') and user_id in app.total_videos_msgs:
        try:
            await app.total_videos_msgs[user_id].delete()
            del app.total_videos_msgs[user_id]
        except:
            pass

    # Clean up the initial "Send video files one by one to merge" message
    if hasattr(app, 'initial_merge_msgs') and user_id in app.initial_merge_msgs:
        try:
            await client.delete_messages(callback_query.message.chat.id, [app.initial_merge_msgs[user_id]])
            del app.initial_merge_msgs[user_id]
        except:
            pass

    # Clean up any temporary files
    temp_dir = f"/usr/temp/{user_id}/"
    if os.path.exists(temp_dir):
        import shutil
        try:
            shutil.rmtree(temp_dir)
            print(f"Cleaned up temp directory for user {user_id} during cancellation: {temp_dir}")
        except Exception as e:
            print(f"Error cleaning up temp directory for user {user_id}: {e}")

    # Send cancellation message
    try:
        await callback_query.message.reply_text("❌ Operation cancelled.")
    except:
        pass
    await callback_query.answer()

@app.on_callback_query(filters.regex("done_sending"))
async def done_sending_callback(client, callback_query):
    user_id = callback_query.from_user.id
    videos = user_videos.get(user_id, [])

    if not videos:
        await callback_query.message.reply_text("❌ No videos to merge.")
        await callback_query.answer()
        return

    # Create temporary directory for user
    temp_dir = f"/usr/temp/{user_id}/"  # Use /usr partition for temp files
    os.makedirs(temp_dir, exist_ok=True)

    # Clean up the "Total videos added" message
    if hasattr(app, 'total_videos_msgs') and user_id in app.total_videos_msgs:
        try:
            await app.total_videos_msgs[user_id].delete()
            del app.total_videos_msgs[user_id]
        except:
            pass

    # Clean up the "Done Sending" message
    if user_id in done_sending_messages:
        old_msg_id = done_sending_messages[user_id]
        try:
            await client.delete_messages(callback_query.message.chat.id, [old_msg_id])
        except Exception:
            pass
        del done_sending_messages[user_id]

    # Clean up the initial "Send video files one by one to merge" message
    if hasattr(app, 'initial_merge_msgs') and user_id in app.initial_merge_msgs:
        try:
            await client.delete_messages(callback_query.message.chat.id, [app.initial_merge_msgs[user_id]])
            del app.initial_merge_msgs[user_id]
        except:
            pass

    try:
        # Download all videos with random filenames preserving original extensions
        downloaded_paths = []

        # First, send the initial download message
        progress_msg = await callback_query.message.reply_text("📥 Starting download...")

        for i, video_msg in enumerate(videos):
            # Generate random filename
            import random
            import string
            random_name = ''.join(random.choices(string.ascii_lowercase + string.digits, k=12))

            # Determine the file extension from the original file
            if video_msg.video:
                ext = video_msg.video.file_name.split('.')[-1] if video_msg.video.file_name else 'mp4'
            elif video_msg.document:
                ext = video_msg.document.file_name.split('.')[-1] if video_msg.document.file_name else 'mp4'
            else:
                ext = 'mp4'

            video_path = os.path.join(temp_dir, f"{random_name}.{ext}")

            progress_callback = ProgressCallback(progress_msg, "download")

            await download_video(client, video_msg, video_path, progress_callback, i+1)
            downloaded_paths.append(video_path)

            # Update progress message to show current count
            await progress_msg.edit_text(f"📥 Downloaded video {i+1}/{len(videos)}")

        # Generate output filename as "merged_video" with original extension from first video
        # Get the extension from the first video to maintain consistency
        first_video_ext = 'mp4'  # default
        if videos and (videos[0].video or videos[0].document):
            if videos[0].video and videos[0].video.file_name:
                first_video_ext = videos[0].video.file_name.split('.')[-1]
            elif videos[0].document and videos[0].document.file_name:
                first_video_ext = videos[0].document.file_name.split('.')[-1]

        output_path = os.path.join(temp_dir, f"merged_video.{first_video_ext}")

        # Update the progress message to show merging status
        await progress_msg.edit_text("🎬 Merging Videos...\n\nTime Elapsed: 00:00:00\nProcessing 2 videos...")

        # Update the progress callback to show the specific format you want
        progress_callback = ProgressCallback(progress_msg, "merge")

        success = await merge_videos(downloaded_paths, output_path, progress_callback)

        # After merging is complete, delete the merging progress message
        try:
            await progress_msg.delete()
        except Exception:
            # If deletion fails, just continue
            pass

        if not success:
            await callback_query.message.reply_text("❌ Error during merging process.")
            return

        # Ask user for custom filename before uploading
        user_states[user_id] = "waiting_for_filename"
        filename_msg = await callback_query.message.reply_text(
            "📝 Enter new filename for your merged video (without extension).\n"
            "Or /skip to use the default name."
        )

        # Store the output path in user data for later use
        if not hasattr(app, 'pending_outputs'):
            app.pending_outputs = {}
        app.pending_outputs[user_id] = {
            'output_path': output_path,
            'videos_count': len(videos),
            'chat_id': callback_query.message.chat.id,
            'user_id': callback_query.from_user.id,  # Store user_id separately
            'filename_msg': filename_msg
        }

        # Clean up the downloaded video files after merging but keep the merged output
        for path in downloaded_paths:
            if os.path.exists(path):
                try:
                    os.remove(path)
                    print(f"Cleaned up downloaded video: {path}")
                except Exception as e:
                    print(f"Error removing downloaded video {path}: {e}")

        # Don't continue with upload here - wait for filename input
        return

    except Exception as e:
        await callback_query.message.reply_text(f"❌ An error occurred: {str(e)}")
        # Clean up in case of error
        import shutil
        if os.path.exists(temp_dir):
            try:
                shutil.rmtree(temp_dir)
                print(f"Cleaned up temp directory for user {user_id} due to error: {temp_dir}")
            except Exception as cleanup_error:
                print(f"Error during error cleanup for user {user_id}: {cleanup_error}")

    try:
        await callback_query.answer()
    except Exception:
        # Ignore callback query errors as they may have expired
        pass

def close_mongo_connection():
    """Close MongoDB connection when the bot shuts down"""
    try:
        mongo_client.close()
        print("MongoDB connection closed.")
    except Exception as e:
        print(f"Error closing MongoDB connection: {e}")

if __name__ == "__main__":
    print("Starting Video Merger Bot...")
    try:
        app.run()
    finally:
        close_mongo_connection()