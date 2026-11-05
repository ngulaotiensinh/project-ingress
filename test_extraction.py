import asyncio
import json
from backend.services.ai_service import extract_tasks

TEST_MESSAGE = """
Báo cáo chị Hoài, anh Đại và các AC đầu mối phụ trách các PMNB,
Chiều nay C12 đã có buổi họp với đầu mối các PMNB để trao đổi về kế hoạch làm việc với các Bộ ngành để hút dữ liệu phục vụ các PMNB. Em xin gửi lại các nội dung đã thống nhất trong buổi họp.
1. Về nội dung tổng hợp trường thông tin các PMNB cần lấy từ Bộ ngành:
- Các PMNB đánh dấu nhu cầu theo từng trường dữ liệu vào file tổng hợp thông tin từ API mà Kho đã cung cấp.
- Các PMNB tổng hợp các trường dữ liệu cần lấy thêm từ các CSDL đã có API và từ các CSDL chưa làm việc trước đó để gửi C12 và Gtel làm đầu vào làm việc với bộ ngành. Hạn hoàn thành trong ngày 13/01/2026.
2. Về kế hoạch làm việc với Bộ ngành:
2.1. Giai đoạn 1
+ Làm việc với Bộ Tư pháp, Bộ Tài chính, Bộ Giáo dục 
+ Gtel cung cấp đặc tả - Hạn 16/01 
+ Các PMNB review và C12 gửi văn bản yêu cầu kèm tài liệu đặc tả để các Bộ ngành xác nhận - Hạn ngày 17/01 
+ C12 mời các Bộ ngành đến làm việc trực tiếp để Bộ ngành xác nhận tài liệu và điều chỉnh nếu có. Hạn 19/01
+ Gtel hiệu chỉnh tài liệu, cấu hình ANG tích hợp dữ liệu bộ ngành, kiểm thử kết nối. Hạn 22/01
+ Gtel chủ trì, D01 và Bộ ngành phối hợp cấu hình chia sẻ dữ liệu, làm tuần tự 3 Bộ, thời gian 02 cho mỗi Bộ. Hạn 28/01
2.2 Giai đoạn 2
+ Làm việc với các bộ còn lại
+ Gtel cung cấp đặc tả - Hạn 22/01 
+ Các PMNB review và C12 gửi văn bản yêu cầu kèm tài liệu đặc tả để các Bộ ngành xác nhận - Hạn 23/01 
+ C12 mời các Bộ ngành đến làm việc trực tiếp để Bộ ngành xác nhận tài liệu và điều chỉnh nếu có. Hạn 26/01
+ Gtel hiệu chỉnh tài liệu, cấu hình ANG tích hợp dữ liệu bộ ngành, kiểm thử kết nối. Hạn 29/01
+ Gtel chủ trì, D01 và Bộ ngành phối hợp cấu hình chia sẻ dữ liệu, làm tuần tự với các bộ ngành còn lại, thời gian ~1 ngày cho mỗi Bộ. Hạn 08/02
3. C12 chủ trì, phối hợp D01 làm công văn gửi Văn phòng Chính phủ yêu cầu cung cấp dữ liệu phục vụ DVC. Hạn cung cấp trong ngày 12/01.
"""

async def main():
    print("--- INPUT MESSAGE ---")
    print(TEST_MESSAGE.strip())
    print("\n--- EXTRACTING TASKS... ---")
    
    try:
        tasks = await extract_tasks(TEST_MESSAGE)
        
        print(f"\nSuccessfully extracted {len(tasks)} tasks:\n")
        for i, task in enumerate(tasks, 1):
            print(f"Task #{i}")
            print(f"Title:       {task.get('title')}")
            print(f"Description: {task.get('description')}")
            print(f"Status:      {task.get('status')}")
            print("-" * 50)
            
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    asyncio.run(main())
