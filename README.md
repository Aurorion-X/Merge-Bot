# 🎬 Video Merger Bot

A powerful and user-friendly Telegram bot that allows users to merge multiple video files into a single video seamlessly. Built with Pyrogram and powered by FFmpeg for efficient video processing.

## ✨ Features

- 🚀 **Fast Video Merging**: Merge multiple video files quickly using FFmpeg's concat demuxer
- 📥 **Large File Support**: Handle videos up to 2GB in total size
- 📁 **Multi-Format Support**: Works with various video formats (MP4, AVI, MOV, MKV, etc.)
- 🖼️ **Custom Thumbnails**: Set personalized thumbnails for merged videos
- 📊 **Real-Time Progress**: Detailed progress tracking for downloads and merges
- 🛠️ **System Monitoring**: Built-in system stats command to monitor resources
- 🗂️ **Efficient Storage**: Uses MongoDB GridFS for thumbnail storage
- 🧹 **Automatic Cleanup**: Temporary files are automatically cleaned up after processing

## 🛠️ Tech Stack

- **Python 3.10+**
- **Pyrogram** - Modern Telegram client library
- **FFmpeg** - Industry-standard multimedia framework
- **MongoDB** - Document database for storing thumbnails
- **GridFS** - MongoDB specification for storing large files
- **Docker** - Containerization for easy deployment

## 🚀 Quick Start

### Prerequisites

- Telegram API credentials ([Telegram](https://my.telegram.org/auth))
- Telegram Bot Token ([BotFather](https://t.me/BotFather))
- MongoDB connection string ([MongoDB](https://www.mongodb.com/))

### Docker Deployment

The easiest way to deploy the bot is using Docker:

```bash
# Clone the repository
git clone https://github.com/Aurorion-X/Merge-Bot mergebot
cd mergebot

# Edit a existing .env file with the required variables
nano .env

# Build and start the bot
sudo docker compose up
```

### Environment Setup

Editing `.env` file with the following variables:

```env
API_ID=your_api_id
API_HASH=your_api_hash
BOT_TOKEN=your_bot_token
MONGODB_URL=your_mongodb_connection_string
```

## 🤖 Bot Commands

- `/start` - Display welcome message and bot instructions
- `/merge` - Start the video merging process
- `/cancel` - Cancel the current operation
- `/stats` - Show system resource usage (RAM, Disk)
- `/set_thumb` - Set a custom thumbnail for merged videos

## 📋 Usage Guide

1. **Start the Bot**: Send `/start` to receive instructions
2. **Initiate Merge**: Send `/merge` to begin the merging process
3. **Upload Videos**: Send video files one by one (max 2GB total)
4. **Mark Completion**: Click "✅ Done Sending" when all videos are uploaded
5. **Name Your Video**: Optionally provide a custom filename for the merged video
6. **Receive Result**: Get your merged video with progress updates

## 🐛 Issues & Support

If you encounter any issues or have suggestions for improvements, please [open an issue](https://github.com/yourusername/mergebot/issues) on GitHub.

## 🙏 Acknowledgments

- [Pyrogram](https://docs.pyrogram.org/) for the excellent Telegram client library
- [FFmpeg](https://ffmpeg.org/) for powerful multimedia processing capabilities
- [MongoDB](https://www.mongodb.com/) for reliable document storage
- The open-source community for countless valuable tools and libraries

---

<div align="center">

**Made with ❤️ for the Telegram Community**

That's all 😐

</div>
