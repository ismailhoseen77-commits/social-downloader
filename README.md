# Video / Photo Downloader Website

TikTok, YouTube, Facebook, Instagram, X, Pinterest, Reddit ইত্যাদি থেকে
ভিডিও/ছবি ডাউনলোডের ওয়েবসাইট। সবাই ব্যবহার করতে পারবে।

> ⚠️ শুধু নিজের কনটেন্ট অথবা যেটা ডাউনলোডের অনুমতি আছে সেটাই ডাউনলোড করো।
> অন্যের কপিরাইট করা ভিডিও অনুমতি ছাড়া ব্যবহার করা যাবে না।

---

## ফোন দিয়ে লাইভ (পাবলিক) করার ধাপ — GitHub + Render (ফ্রি)

### ধাপ ১: GitHub-এ কোড তোলা
1. ফোনের ব্রাউজারে **github.com** খুলে লগইন করো।
2. উপরে **+** চাপ দিয়ে **New repository** বাছো।
3. নাম দাও: `social-downloader` → **Public** রাখো → **Create repository** চাপ দাও।
4. এই প্রজেক্টের zip ফাইলটা ফোনে খুলে (extract) ভেতরের ফাইলগুলো বের করো।
5. GitHub repo-তে **Add file → Upload files** চাপ দিয়ে এই ফাইলগুলো আপলোড করো:
   - `app.py`
   - `requirements.txt`
   - `Dockerfile`
   - `render.yaml`
   - `README.md`
   - `static/index.html` (আগে repo-তে `static` নামে ফোল্ডার বানিয়ে তার ভেতরে রাখতে হবে,
     অথবা upload করার সময় ফোল্ডারসহ বাছাই করো)
6. **Commit changes** চাপ দাও।

### ধাপ ২: Render-এ লাইভ করা (ফ্রি)
1. ব্রাউজারে **render.com** খুলে **Get Started** → **GitHub দিয়ে সাইন আপ/লগইন** করো।
2. **New +** → **Web Service** বাছো।
3. তোমার `social-downloader` repo-টা বাছো (প্রথমবার GitHub অনুমতি চাইতে পারে, **Allow** দাও)।
4. সেটিংস:
   - **Name:** `social-downloader` (বা তোমার পছন্দের নাম)
   - **Runtime / Language:** Docker (Dockerfile দেখে নিজে থেকেই বুঝবে)
   - **Instance type / Plan:** **Free**
5. **Create Web Service / Deploy** চাপ দাও।
6. ৩–৫ মিনিট অপেক্ষা করো। উপরে একটা লিংক আসবে, যেমন:
   `https://social-downloader.onrender.com`
   — এটাই তোমার পাবলিক ওয়েবসাইটের লিংক। সবাইকে এই লিংক দিলেই চলবে।

### পরে কোড বদলাতে চাইলে
GitHub repo-তে ফাইল বদলে Commit করলেই Render নিজে থেকে নতুন version লাইভ করে দেবে।

---

## জানা দরকার (সীমাবদ্ধতা)

- **ফ্রি Render ঘুমায়:** কিছুক্ষণ কেউ না ঢুকলে সাইট "ঘুমিয়ে" যায়। পরের বার
  খুলতে ৩০–৬০ সেকেন্ড বেশি লাগতে পারে। এটা ফ্রি প্ল্যানের নিয়ম।
- **Private ভিডিও হবে না:** যেই ভিডিও/ছবি দেখতে লগইন লাগে বা private,
  সেটা ডাউনলোড হবে না। সাইটে পরিষ্কার করে error দেখাবে।
- **YouTube মাঝে মাঝে ব্লক করে:** YouTube অনেক সময় সার্ভারের IP ব্লক করে দেয়,
  তখন কিছু YouTube ভিডিও নাও হতে পারে। TikTok/Facebook/Pinterest সাধারণত ভালো চলে।
- **সীমা:** সর্বোচ্চ ৩০ মিনিটের ভিডিও, সর্বোচ্চ 200 MB ফাইল। একই মানুষ
  অল্প সময়ে অনেকবার চেষ্টা করলে কিছুক্ষণ অপেক্ষা করতে বলবে (rate limit)।
- **পাসওয়ার্ড/কুকি নেওয়া হয় না:** সাইট কারো অ্যাকাউন্টের পাসওয়ার্ড বা cookie
  চায় না, রাখেও না।
- **কপিরাইট:** অন্যের ভিডিও ডাউনলোড করে নিজের বলে চালানো যাবে না।

## নিজের কম্পিউটারে চালাতে চাইলে (ঐচ্ছিক)

```bash
pip install -r requirements.txt
python app.py
# ব্রাউজারে খোলো: http://localhost:8000
```

## ফাইলগুলো কী কী

| ফাইল | কাজ |
|---|---|
| `app.py` | সার্ভার (Python + yt-dlp) |
| `static/index.html` | ওয়েবসাইটের ডিজাইন (বাংলা + English, মোবাইল-ফার্স্ট) |
| `requirements.txt` | দরকারি প্যাকেজ (yt-dlp) |
| `Dockerfile` | Render-এ চালানোর রেসিপি (ffmpeg সহ) |
| `render.yaml` | Render ফ্রি প্ল্যানের সেটিংস |
